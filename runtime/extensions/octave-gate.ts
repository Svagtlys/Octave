/**
 * octave-gate — Octave's policy gate for pi sessions (ADR 0004, Phase 2).
 *
 * Loads `octave-gate.json` from the agent directory (PI_CODING_AGENT_DIR,
 * rendered by the Octave shell) and enforces it on every tool call via
 * the `tool_call` hook. This is a GUARDRAIL AGAINST THE MODEL, not a
 * security boundary against a hostile user (single trust domain, see
 * ADR 0004): the goal is that a confused model can't shell out or stomp
 * files the assistant has no business touching.
 *
 * Policy file shape (all keys optional; missing file = built-in default):
 * {
 *   "denyTools": ["bash"],
 *   "pathGuard": {
 *     "writeTools": ["write", "edit"],
 *     "allowRoots": ["/srv/octave-workspace"],
 *     "denyBasenames": [".env", "id_rsa", "credentials.json"]
 *   }
 * }
 *
 * allowRoots empty/absent  -> path checks skipped (denyBasenames still on).
 * Path resolution: relative tool paths resolve against the process cwd,
 * same as the tools themselves. Symlinks are NOT followed here (v1); the
 * denied lists stay cheap best-effort, matching the guardrail posture.
 */

import * as fs from "node:fs";
import * as path from "node:path";

interface PathGuard {
  writeTools?: string[];
  allowRoots?: string[];
  denyBasenames?: string[];
}

interface GatePolicy {
  denyTools?: string[];
  pathGuard?: PathGuard;
}

const DEFAULT_POLICY: GatePolicy = {
  denyTools: [],
  pathGuard: {
    writeTools: ["write", "edit"],
    allowRoots: [],
    denyBasenames: [".env", ".env.local", "id_rsa", "id_ed25519", "credentials.json"],
  },
};

function agentDir(): string {
  return (
    process.env.PI_CODING_AGENT_DIR ?? path.join(process.env.HOME ?? ".", ".pi/agent")
  );
}

function loadPolicy(log: (msg: string) => void): GatePolicy {
  const file = path.join(agentDir(), "octave-gate.json");
  try {
    const raw = fs.readFileSync(file, "utf-8");
    const parsed = JSON.parse(raw) as GatePolicy;
    return {
      denyTools: parsed.denyTools ?? DEFAULT_POLICY.denyTools,
      pathGuard: { ...DEFAULT_POLICY.pathGuard, ...parsed.pathGuard },
    };
  } catch (err: unknown) {
    const code = (err as NodeJS.ErrnoException)?.code;
    if (code !== "ENOENT") log(`octave-gate: unreadable policy (${String(err)}); using defaults`);
    return DEFAULT_POLICY;
  }
}

export default function (pi: any) {
  const warn = (msg: string) => console.error(`[octave-gate] ${msg}`);
  const policy = loadPolicy(warn);

  const deny = new Set((policy.denyTools ?? []).map((t) => t.toLowerCase()));
  const guard = policy.pathGuard ?? {};
  const writeTools = new Set((guard.writeTools ?? ["write", "edit"]).map((t) => t.toLowerCase()));
  const allowRoots = (guard.allowRoots ?? []).map((r) => path.resolve(r));
  const denyBasenames = new Set(guard.denyBasenames ?? []);

  pi.on("tool_call", async (event: any) => {
    const name = String(event.toolName ?? "").toLowerCase();

    if (deny.has(name)) {
      return { block: true, reason: `octave-gate: tool '${name}' is disabled by policy` };
    }

    if (writeTools.has(name)) {
      const target = (event.input as Record<string, unknown> | undefined)?.path;
      if (typeof target !== "string" || target.length === 0) {
        return { block: true, reason: "octave-gate: write/edit without a usable path" };
      }
      const abs = path.resolve(target);
      if (denyBasenames.has(path.basename(abs))) {
        return { block: true, reason: `octave-gate: '${path.basename(abs)}' is protected` };
      }
      if (allowRoots.length > 0 && !allowRoots.some((root) => isWithin(abs, root))) {
        return {
          block: true,
          reason: `octave-gate: ${abs} is outside the allowed write roots`,
        };
      }
    }
    return undefined; // allow
  });
}

function isWithin(child: string, root: string): boolean {
  const rel = path.relative(root, child);
  return rel === "" || (!rel.startsWith("..") && !path.isAbsolute(rel));
}
