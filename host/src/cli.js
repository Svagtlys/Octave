// octave-pi-host — run Octave's pi agent on your own PC.
//
// Flow:
//   1. `pair`   redeem a pairing code from the Octave web UI (one time)
//   2. `run`    keep a dial-out connection to the server; when it asks
//               for a session, pull the latest pi-home bundle and spawn
//               the pinned pi — transcripts and config stay on this disk
//
// Windows-friendly: no Python, no symlinks, no admin rights, npx-spawns
// pi itself. Node 18+ is the only requirement.

import { spawn } from "node:child_process";
import crypto from "node:crypto";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import readline from "node:readline/promises";
import { extractStoredZip } from "./unzip.js";

// WebSocket with a fallback ladder: the `ws` package (npx form, Node 18+)
// else the runtime's global WebSocket (Node 22+, the curl-download form
// — see the Octave backend's /api/devices/host.mjs). The adapter mimics
// the `ws` surface this file uses: on()/send()/close()/readyState, and
// moves the bearer token from headers to ?token= (browser WebSockets
// cannot set headers; the Octave WS endpoint accepts the query param).
let WebSocket;
try {
  ({ default: WebSocket } = await import("ws"));
} catch {
  if (!globalThis.WebSocket) {
    console.error("octave-pi-host: Node >= 22 (or the 'ws' package) is required");
    process.exit(1);
  }
  class GlobalWebSocket {
    static OPEN = 1;
    constructor(url, options) {
      let finalUrl = url;
      const auth = options?.headers?.Authorization ?? "";
      if (auth) {
        finalUrl += (url.includes("?") ? "&" : "?") + "token=" + encodeURIComponent(auth.replace(/^Bearer\s+/, ""));
      }
      this._ws = new globalThis.WebSocket(finalUrl);
    }
    on(event, handler) {
      if (event === "message") this._ws.onmessage = (e) => handler(e.data);
      else if (event === "open") this._ws.onopen = () => handler();
      else if (event === "close") this._ws.onclose = (e) => handler(e.code ?? 1006);
      else if (event === "error") this._ws.onerror = (e) => handler(e);
      return this;
    }
    send(data) { this._ws.send(data); }
    close() { this._ws.close(); }
    get readyState() { return this._ws.readyState; }
  }
  WebSocket = GlobalWebSocket;
}

export const PI_PACKAGE = "@earendil-works/pi-coding-agent";
export const PI_VERSION = "1.10.0"; // keep in lockstep with Octave's pin

const RECONNECT_MIN = 1000;
const RECONNECT_MAX = 30_000;

// -- config --------------------------------------------------------------------

export function configDir() {
  if (process.platform === "win32") {
    return path.join(process.env.APPDATA || path.join(os.homedir(), "AppData", "Roaming"), "octave-pi-host");
  }
  const xdg = process.env.XDG_CONFIG_HOME || path.join(os.homedir(), ".config");
  return path.join(xdg, "octave-pi-host");
}

function loadConfig(dir = configDir()) {
  const file = path.join(dir, "config.json");
  if (!fs.existsSync(file)) return null;
  try {
    return JSON.parse(fs.readFileSync(file, "utf8"));
  } catch {
    throw new Error(`config file is not valid JSON: ${file}`);
  }
}

function saveConfig(cfg, dir = configDir()) {
  fs.mkdirSync(dir, { recursive: true });
  fs.writeFileSync(path.join(dir, "config.json"), JSON.stringify(cfg, null, 2));
  try {
    fs.chmodSync(path.join(dir, "config.json"), 0o600); // best effort on Windows
  } catch {
    /* Windows ignores POSIX modes; fine */
  }
}

// -- pair ----------------------------------------------------------------------

export async function cmdPair(args, { dir = configDir(), log = console } = {}) {
  const server = args.find((a) => !a.startsWith("--"));
  const flag = (name) => {
    const i = args.indexOf(name);
    return i >= 0 ? args[i + 1] : undefined;
  };
  const code = flag("--code");
  let name = flag("--name");
  if (!server) throw new Error("usage: octave-pi-host pair <server-url> [--code XXX] [--name 'Study PC']");
  if (!code || !name) {
    const rl = readline.createInterface({ input: process.stdin, output: process.stdout });
    try {
      if (!name) name = (await rl.question("Device name (shown in Octave): ")).trim() || os.hostname();
    } finally {
      rl.close();
    }
  }
  const url = `${server.replace(/\/+$/, "")}/api/devices/pair`;
  log.log?.(`pairing with ${url} ...`);
  const res = await fetch(url, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ code: code || (await promptCode()), device_name: name }),
  });
  if (!res.ok) {
    const detail = await res.text().catch(() => "");
    throw new Error(`pairing failed (${res.status}): ${detail.slice(0, 200)}`);
  }
  const body = await res.json();
  saveConfig({ server, token: body.device_token, name }, dir);
  log.log?.(`paired ✓  device "${name}". Now run: octave-pi-host run`);
}

async function promptCode() {
  const rl = readline.createInterface({ input: process.stdin, output: process.stdout });
  try {
    return (await rl.question("Pairing code (from the Octave Devices page): ")).trim();
  } finally {
    rl.close();
  }
}

// -- run (the daemon) -----------------------------------------------------------

export async function cmdRun({ dir = configDir(), log = console } = {}) {
  const cfg = loadConfig(dir);
  if (!cfg?.token) throw new Error("not paired yet — run: octave-pi-host pair <server-url>");
  let backoff = RECONNECT_MIN;
  // eslint-disable-next-line no-constant-condition
  while (true) {
    try {
      await runConnection(cfg, dir, log);
      backoff = RECONNECT_MIN; // clean end means the server was reachable
    } catch (err) {
      log.error?.(`connection error: ${err.message ?? err}`);
    }
    log.log?.(`reconnecting in ${Math.round(backoff / 1000)}s ...`);
    await sleep(backoff);
    backoff = Math.min(backoff * 2, RECONNECT_MAX);
  }
}

function runConnection(cfg, dir, log) {
  return new Promise((resolve, reject) => {
    const wsUrl = wsUrlFor(cfg.server, cfg.token);
    log.log?.(`connecting to ${cfg.server} ...`);
    const ws = new WebSocket(wsUrl, { headers: { Authorization: `Bearer ${cfg.token}` } });
    // Multi-session (v2): one child per pi session, keyed by sid. The
    // backend multiplexes several Octave chats over this single dial-out
    // socket; every pi frame is tagged with its sid so we route to the
    // right child. Announce capability so an older single-session backend
    // can keep driving us one-at-a-time.
    const sessions = new Map(); // sid -> { child, outBuf }
    const refreshLock = new Map(); // homeDir -> in-flight refresh promise
    const killSession = (sid) => {
      const s = sessions.get(sid);
      if (s && s.child && !s.child.killed) {
        try { s.child.kill(); } catch { /* already gone */ }
      }
    };

    ws.on("open", () => {
      send(ws, { type: "_host_hello", multi: true });
      log.log?.("connected — waiting for sessions");
    });
    ws.on("close", () => {
      for (const sid of sessions.keys()) killSession(sid);
      resolve();
    });
    ws.on("error", (err) => {
      for (const sid of sessions.keys()) killSession(sid);
      reject(err);
    });
    ws.on("message", (raw) => {
      let msg;
      const text = String(raw);
      try {
        msg = JSON.parse(text);
      } catch {
        return; // not JSON: nothing for us to do
      }
      const sid = String(msg?.sid ?? "");
      if (msg?.type === "octave_spawn") {
        spawnSession(msg).catch((err) => {
          log.error?.(`spawn failed: ${err.message ?? err}`);
          send(ws, { type: "_host_exit", sid, code: null });
          send(ws, { type: "_host_stderr", sid, line: String(err.message ?? err) });
        });
      } else if (msg?.type === "octave_kill") {
        if (sid) killSession(sid);
        else for (const k of sessions.keys()) killSession(k);
      } else if (msg?.type === "octave_data") {
        const s = sessions.get(sid);
        if (s && s.child && s.child.stdin && s.child.stdin.writable) {
          if (process.env.OCTAVE_HOST_DEBUG) log.log?.(`-> pi[${sid}]: ${text.slice(0, 160)}`);
          const line = typeof msg.line === "string" ? msg.line : JSON.stringify(msg.pi ?? {});
          s.child.stdin.write(line + "\n");
        }
      } else if (msg?.type === "_host_files") {
        handleFilesOp(msg).catch((err) => {
          log.error?.(`file op failed: ${err.message ?? err}`);
          send(ws, { type: "_host_files_resp", req: msg?.req, ok: false, reason: "host_error" });
        });
      }
      // Any other frame (including raw pi JSON from a legacy backend) is
      // ignored: a multi-capable backend always wraps pi I/O in octave_data.
    });

    // -- session-file handoff (ADR 0006 M1) ---------------------------------
    // Same contract as the Python daemon (host.py _files_op): append-only
    // line-prefix copy relation, header validation before any write,
    // atomic replace. Sessions live under homes/<home>/sessions.

    function sessionsDir(msg) {
      const home = String(msg.home ?? "default").replace(/[^A-Za-z0-9._-]/g, "_");
      return path.join(dir, "homes", home, "sessions");
    }

    function completeLines(buf) {
      // Whole lines only: a torn trailing partial line never counts
      // (mirrors session_files._complete_lines).
      const parts = buf.toString("utf8").split("\n");
      if (!buf.toString("utf8").endsWith("\n")) parts.pop();
      return parts.filter((l) => l.length > 0);
    }

    function classifyCopy(localBuf, incomingBuf) {
      if (localBuf.equals(incomingBuf)) return "identical";
      const ll = completeLines(localBuf);
      const il = completeLines(incomingBuf);
      if (ll.length === il.length && ll.every((l, i) => l === il[i])) return "identical";
      const n = Math.min(ll.length, il.length);
      for (let i = 0; i < n; i++)
        if (ll[i] !== il[i]) return "diverged";
      return il.length > ll.length ? "incoming_newer" : "local_newer";
    }

    function headSha(buf) {
      const lines = completeLines(buf);
      if (!lines.length) return "";
      return crypto.createHash("sha256").update(lines[lines.length - 1], "utf8").digest("hex");
    }

    function findSessionFile(sessions, id) {
      const suffix = `_${id}.jsonl`;
      let names;
      try {
        names = fs.readdirSync(sessions).filter((n) => n.endsWith(suffix));
      } catch {
        return null;
      }
      names.sort();
      return names.length ? path.join(sessions, names[names.length - 1]) : null;
    }

    async function handleFilesOp(msg) {
      const resp = { type: "_host_files_resp", req: msg?.req };
      const id = String(msg?.pi_session_id ?? "");
      if (!/^[A-Za-z0-9._-]{1,64}$/.test(id)) {
        send(ws, { ...resp, ok: false, reason: "bad_id" });
        return;
      }
      const sessions = sessionsDir(msg ?? {});
      if (msg.op === "export") {
        const file = findSessionFile(sessions, id);
        if (!file) {
          send(ws, { ...resp, ok: false, reason: "not_found" });
          return;
        }
        const data = fs.readFileSync(file);
        send(ws, {
          ...resp,
          ok: true,
          data_b64: data.toString("base64"),
          byte_len: data.length,
          head_sha256: headSha(data),
        });
      } else if (msg.op === "import") {
        const data = Buffer.from(String(msg.data_b64 ?? ""), "base64");
        const lines = completeLines(data);
        let head = null;
        try {
          head = JSON.parse(lines[0] ?? "");
        } catch {
          /* bad_header below */
        }
        if (!head || head.type !== "session" || head.id !== id) {
          send(ws, { ...resp, ok: false, reason: "bad_header" });
          return;
        }
        const existing = findSessionFile(sessions, id);
        if (existing) {
          const rel = classifyCopy(fs.readFileSync(existing), data);
          if (rel !== "incoming_newer") {
            send(ws, { ...resp, ok: rel === "identical", applied: false, reason: rel });
            return;
          }
        } else {
          fs.mkdirSync(sessions, { recursive: true });
        }
        const target =
          existing ?? path.join(sessions, `${new Date().toISOString().replace(/:/g, "-")}_${id}.jsonl`);
        const tmp = `${target}.tmp-${crypto.randomBytes(4).toString("hex")}`;
        fs.writeFileSync(tmp, data);
        fs.renameSync(tmp, target);
        send(ws, { ...resp, ok: true, applied: true, head_sha256: headSha(data) });
      } else {
        send(ws, { ...resp, ok: false, reason: "unknown_op" });
      }
    }

    async function spawnSession(msg) {
      const sid = String(msg.sid ?? "").replace(/[^A-Za-z0-9._-]/g, "_") || "default";
      const existing = sessions.get(sid);
      if (existing && existing.child && existing.child.exitCode === null) {
        throw new Error(`session ${sid} is already running on this device`);
      }
      const home = String(msg.home ?? "default").replace(/[^A-Za-z0-9._-]/g, "_");
      const homeDir = path.join(dir, "homes", home);
      // Serialize bundle refresh + dep install per HOME: concurrent
      // sessions of the same user share this dir; the first spawn does the
      // work, the rest await the same promise (no double npm-install race).
      if (!refreshLock.has(homeDir)) {
        const work = (async () => {
          await refreshBundle(cfg, homeDir, log);
          try {
            await ensureExtensionDeps(homeDir, log);
          } catch (err) {
            log.error?.(`extension deps install failed (spawning anyway): ${err.message ?? err}`);
            send(ws, {
              type: "_host_stderr",
              sid,
              line: `warning: extension deps install failed (pi may fetch them itself): ${String(err.message ?? err).slice(0, 200)}`,
            });
          }
        })().finally(() => refreshLock.delete(homeDir));
        refreshLock.set(homeDir, work);
      }
      await refreshLock.get(homeDir);

      const { command, prefixArgs, shell } = piCommand(cfg);
      const args = [...prefixArgs, ...(Array.isArray(msg.args) ? msg.args : [])];
      log.log?.(`spawning pi for user ${home} [${sid}]: ${command} ${args.join(" ")}`);
      const child = spawn(command, args, {
        cwd: homeDir,
        env: {
          ...process.env,
          PI_CODING_AGENT_DIR: homeDir,
          PI_CODING_AGENT_SESSION_DIR: path.join(homeDir, "sessions"),
        },
        shell,
        windowsHide: true,
      });
      const entry = { child, outBuf: "" };
      sessions.set(sid, entry);
      send(ws, { type: "_host_ready", sid, pid: child.pid });

      child.stdout.on("data", (chunk) => {
        entry.outBuf += chunk.toString("utf8");
        const lines = entry.outBuf.split("\n");
        entry.outBuf = lines.pop();
        for (const line of lines)
          if (line.trim()) {
            if (process.env.OCTAVE_HOST_DEBUG) log.log?.(`pi[${sid}] ->: ${line.slice(0, 160)}`);
            send(ws, { type: "_host_data", sid, line });
          }
      });
      child.stderr.on("data", (chunk) => {
        for (const line of chunk.toString("utf8").split("\n")) {
          if (line.trim()) send(ws, { type: "_host_stderr", sid, line: line.trimEnd() });
        }
      });
      const reap = (code, signal) => {
        if (sessions.get(sid) !== entry) return; // already superseded
        sessions.delete(sid);
        send(ws, {
          type: "_host_exit",
          sid,
          code: code ?? (signal ? 128 : null),
          signal: signal ?? null,
        });
      };
      child.on("exit", (code, signal) => {
        log.log?.(`pi exited [${sid}]: code=${code} signal=${signal}`);
        reap(code, signal);
      });
      child.on("error", (err) => {
        log.error?.(`pi failed to start [${sid}]: ${err.message}`);
        send(ws, { type: "_host_stderr", sid, line: err.message });
        reap(null, null);
      });
    }
  });
}

async function ensureExtensionDeps(homeDir, log) {
  // pi auto-installs extension deps at boot — racing model registration
  // and killing the first spawn on a cold device. Install once, here,
  // visibly; afterwards this is an instant no-op check.
  const npmDir = path.join(homeDir, "npm");
  const pkg = path.join(npmDir, "package.json");
  if (!fs.existsSync(pkg)) return; // no extension deps declared
  const stamp = path.join(npmDir, "node_modules", ".octave-install-ok");
  const wants = JSON.stringify(
    Object.keys(JSON.parse(fs.readFileSync(pkg, "utf8")).dependencies ?? {}),
  );
  if (fs.existsSync(stamp) && fs.readFileSync(stamp + ".deps", "utf8") === wants) {
    patchLocalModelsContextProbe(npmDir, log); // may be installed-but-unpatched
    return; // same dependency set — done
  }
  const runNpm = (args) =>
    new Promise((resolve, reject) => {
      const child = spawn("npm", [...args, "--prefer-offline", "--no-audit", "--no-fund"], {
        cwd: npmDir,
        shell: process.platform === "win32", // npm.cmd on Windows
        windowsHide: true,
        stdio: ["ignore", "pipe", "pipe"],
      });
      let stderr = "";
      child.stderr?.on("data", (c) => (stderr += c.toString()));
      child.on("exit", (code) =>
        code === 0
          ? resolve()
          : reject(new Error(`npm ${args[0]} failed (${code}): ${stderr.slice(0, 300)}`)),
      );
      child.on("error", (err) =>
        reject(new Error(`npm unavailable (install Node.js): ${err.message}`)),
      );
    });
  log.log?.(`installing extension deps in ${npmDir} (one-time) ...`);
  try {
    if (fs.existsSync(path.join(npmDir, "package-lock.json"))) {
      await runNpm(["ci"]);
    } else {
      await runNpm(["install"]);
    }
  } catch (err) {
    if (!fs.existsSync(path.join(npmDir, "package-lock.json"))) throw err;
    log.log?.(`npm ci failed (${err.message}) — retrying with npm install`);
    await runNpm(["install"]); // lock drift across platforms: be forgiving
  }
  patchLocalModelsContextProbe(npmDir, log);
  fs.writeFileSync(stamp, new Date().toISOString());
  fs.writeFileSync(stamp + ".deps", wants);
}

function patchLocalModelsContextProbe(npmDir, log) {
  // Devices install pi-local-models fresh from npm, so the backend image's
  // build patch never reaches them. Apply the same Lemonade context-probe
  // fix to the installed copy so pi learns each model's real context window
  // (else every model falls back to DEFAULT_CTX_WINDOW=128000 and pi's
  // auto-compaction misfires — too late for small models -> 400 overflow).
  // Idempotent (marker-guarded) and best-effort (never blocks a spawn).
  const file = path.join(
    npmDir, "node_modules", "pi-local-models", "extensions", "local-models.ts",
  );
  let src;
  try {
    src = fs.readFileSync(file, "utf8");
  } catch {
    return; // not installed (offline / no extension deps) — nothing to do
  }
  if (src.includes("octave:ctx-probe")) return; // already patched
  const from =
    '        if (!id || hasContext(model)) continue;\n        const info = (await openAiApiCall(config, "/api/show", "POST", { name: id }, signal).catch(() => undefined)) as';
  if (!src.includes(from)) {
    if (log?.log) log.log("pi-local-models context probe: anchor not found (upstream drift?) — leaving unpatched");
    return;
  }
  const to =
    '        if (!id || hasContext(model)) continue;\n' +
    '        // octave:ctx-probe Lemonade reports TOTAL ctx-size; each --parallel slot\n' +
    '        // gets total/parallel, the real per-agent window pi must not exceed.\n' +
    '        const detail = (await openAiApiCall(config, `/v1/models/${encodeURIComponent(id)}`, "GET", undefined, signal).catch(() => undefined)) as\n' +
    '            { context_length?: number; recipe_options?: { llamacpp_args?: string } } | undefined;\n' +
    '        const total = detail?.context_length;\n' +
    '        if (typeof total === "number" && total > 0) {\n' +
    '            const pm = /--parallel\\s+(\\d+)/.exec(String(detail?.recipe_options?.llamacpp_args ?? ""));\n' +
    '            const par = pm ? Math.max(1, parseInt(pm[1], 10)) : 1;\n' +
    '            model.context_length = Math.floor(total / par);\n' +
    '            continue;\n' +
    '        }\n' +
    '        const info = (await openAiApiCall(config, "/api/show", "POST", { name: id }, signal).catch(() => undefined)) as';
  try {
    fs.writeFileSync(file, src.replace(from, to));
    if (log?.log) log.log("pi-local-models patched: Lemonade detail-endpoint context probe");
  } catch (err) {
    if (log?.error) log.error(`pi-local-models context patch failed: ${err.message}`);
  }
}

function piCommand(cfg) {
  // Explicit path wins (offline installs, non-standard setups).
  if (cfg.piBin) return { command: cfg.piBin, prefixArgs: [], shell: false };
  // A pi the user already installed (official binary or npm global) beats
  // the npx path — no cold registry install on first session, and no
  // exposure to npm blips once a machine has pi.
  for (const candidate of [
    path.join(os.homedir(), ".pi", "agent", "bin", process.platform === "win32" ? "pi.exe" : "pi"),
    path.join(os.homedir(), ".local", "bin", process.platform === "win32" ? "pi.exe" : "pi"),
  ]) {
    if (fs.existsSync(candidate)) return { command: candidate, prefixArgs: [], shell: false };
  }
  // Otherwise npx the pinned package (cached after first run; npx.cmd on
  // Windows needs a shell).
  return {
    command: "npx",
    prefixArgs: ["-y", "--prefer-offline", `${PI_PACKAGE}@${cfg.piVersion ?? PI_VERSION}`],
    shell: process.platform === "win32",
  };
}

async function refreshBundle(cfg, homeDir, log) {
  const url = `${cfg.server.replace(/\/+$/, "")}/api/devices/bundle`;
  const res = await fetch(url, { headers: { Authorization: `Bearer ${cfg.token}` } });
  if (!res.ok) {
    const body = await res.text().catch(() => "");
    throw new Error(`bundle fetch failed (${res.status}): ${body.slice(0, 200)}`);
  }
  const buf = Buffer.from(await res.arrayBuffer());
  const files = extractStoredZip(buf, homeDir);
  // Manifest hygiene: the bundle is machine-owned. Files the server
  // stopped shipping (e.g. SYSTEM.md after the prompt is cleared in the
  // UI) must vanish, or a stale render shadows pi's default forever.
  // Only files THIS list created are ever deleted — user additions are
  // never touched.
  const manifestPath = path.join(homeDir, ".octave-bundle-manifest.json");
  let previous = [];
  try {
    previous = JSON.parse(fs.readFileSync(manifestPath, "utf8"));
  } catch {
    /* first refresh: nothing to sweep */
  }
  const current = new Set(files);
  for (const rel of previous) {
    if (!current.has(rel)) {
      try {
        fs.rmSync(path.join(homeDir, rel), { force: true });
      } catch {
        /* best effort; a vanished file is a success */
      }
    }
  }
  fs.writeFileSync(manifestPath, JSON.stringify(files));
  // The server renders device-absolute paths it cannot know (the bridge
  // lives at <homeDir>/octave-recall-bridge.js ONLY once it lands here).
  // It writes the token __OCTAVE_HOME__; we own the landing path.
  const mcpPath = path.join(homeDir, "mcp.json");
  if (fs.existsSync(mcpPath)) {
    const text = fs.readFileSync(mcpPath, "utf8");
    if (text.includes("__OCTAVE_HOME__")) {
      fs.writeFileSync(
        mcpPath,
        text.replaceAll("__OCTAVE_HOME__", homeDir.split(path.sep).join("/"))
      );
    }
  }
  log.log?.(`bundle refreshed: ${files.length} files -> ${homeDir}`);
}

// -- status --------------------------------------------------------------------

export async function cmdStatus({ dir = configDir(), log = console } = {}) {
  const cfg = loadConfig(dir);
  if (!cfg) {
    log.log?.(`not paired (config: ${dir})`);
    return;
  }
  log.log?.(`paired to ${cfg.server} as "${cfg.name}"`);
  const homes = path.join(dir, "homes");
  if (fs.existsSync(homes)) {
    for (const user of fs.readdirSync(homes)) log.log?.(`  home: ${user}`);
  }
}

// -- helpers -------------------------------------------------------------------

export function wsUrlFor(server, token) {
  const base = server.replace(/\/+$/, "").replace(/^http/, "ws"); // http->ws, https->wss
  return `${base}/ws/pi-host?token=${encodeURIComponent(token)}`;
}

function send(ws, payload) {
  if (ws.readyState !== WebSocket.OPEN) return;
  ws.send(typeof payload === "string" ? payload : JSON.stringify(payload));
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

// -- CLI dispatch ---------------------------------------------------------------

export async function main(argv) {
  const [cmd, ...rest] = argv;
  switch (cmd) {
    case "pair":
      return cmdPair(rest);
    case "run":
      return cmdRun();
    case "status":
      return cmdStatus();
    case "--help":
    case undefined:
      console.log(`octave-pi-host — run Octave's agent on your own PC

  octave-pi-host pair <server-url> [--code XXX] [--name "Study PC"]
  octave-pi-host run
  octave-pi-host status
`);
      return;
    default:
      throw new Error(`unknown command: ${cmd} (try --help)`);
  }
}
