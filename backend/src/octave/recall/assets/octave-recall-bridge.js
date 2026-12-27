#!/usr/bin/env node
// octave-recall-bridge — the recall MCP server for PAIRED DEVICE homes.
//
// Device pi homes cannot spawn Octave's Python recall server (that
// interpreter lives on the server), so pi talks instead to this ~100-line
// stdio MCP shim. It forwards the three recall tools to the Octave
// backend (POST /api/devices/recall) with the device token; memory and
// embeddings stay server-side. Shipped inside the home bundle by
// PiRuntime.device_bundle; mcp.json points at:
//   command: node, args: ["octave-recall-bridge.js"]
//   env: OCTAVE_SERVER_URL, OCTAVE_DEVICE_TOKEN
//
// Protocol: newline-delimited JSON-RPC 2.0 over stdio (MCP stdio).

const SERVER = process.env.OCTAVE_SERVER_URL;
const TOKEN = process.env.OCTAVE_DEVICE_TOKEN;
if (!SERVER || !TOKEN) {
  console.error("octave-recall-bridge: OCTAVE_SERVER_URL and OCTAVE_DEVICE_TOKEN are required");
  process.exit(1);
}

// Pairing happens over whatever scheme the browser used (often plain http),
// and the public host then 308-redirects to https — but undici strips the
// Authorization header when following that redirect → 401 "unknown device
// token". Upgrade PUBLIC hosts straight to https; leave LAN/localhost on
// whatever they were given (no TLS there).
function apiBase() {
  let s = SERVER.replace(/\/+$/, "");
  if (/^http:\/\//i.test(s)) {
    const host = new URL(s).hostname;
    const isPrivate = /^(localhost|127\.|10\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.|[0-9a-f:]+%)/i.test(host)
      || host.endsWith(".local") || host.endsWith(".lan");
    if (!isPrivate) s = s.replace(/^http:/i, "https:");
  }
  return s;
}

const TOOLS = [
  {
    name: "recall_memory",
    description:
      "Semantic search over the user's memory vault. Returns the closest memories with distances.",
    inputSchema: {
      type: "object",
      properties: {
        query: { type: "string", description: "what you are looking for, as a sentence" },
        kind: { type: "string", description: "optional filter (note, preference, skill, prompt, session_summary, transcript_chunk)" },
        limit: { type: "number", description: "max results (default 5)" },
      },
      required: ["query"],
    },
  },
  {
    name: "remember",
    description:
      "Store a durable memory (object locations, purchases, people, routines). Re-statements should upsert under the SAME name.",
    inputSchema: {
      type: "object",
      properties: {
        name: { type: "string" },
        content: { type: "string" },
        kind: { type: "string", description: "note (default), preference, skill, prompt" },
      },
      required: ["name", "content"],
    },
  },
  {
    name: "list_memories",
    description: "List recent memories (newest first), optionally filtered by kind.",
    inputSchema: {
      type: "object",
      properties: {
        kind: { type: "string" },
        limit: { type: "number" },
      },
    },
  },
  {
    name: "list_agents",
    description:
      "List the agent definitions available in this household (named personas pickable per session). Use before create_agent to avoid duplicating an existing name.",
    inputSchema: { type: "object", properties: {} },
  },
  {
    name: "list_model_tags",
    description:
      "List the model capability tags defined in Settings. create_agent requires at least one of these to exist; this is how you discover valid tag names.",
    inputSchema: { type: "object", properties: {} },
  },
  {
    name: "create_agent",
    description:
      "Create a new agent definition (owner-only): a named persona the user can pick per session, bound to model capability tags with an optional custom prompt.",
    inputSchema: {
      type: "object",
      properties: {
        name: { type: "string", description: "human-readable agent name, 1-64 chars" },
        model_tags: {
          type: "array",
          items: { type: "string" },
          description: "capability tags that already exist in Settings (see list_model_tags); at least one",
        },
        prompt: { type: "string", description: "optional system-prompt text for this agent" },
      },
      required: ["name", "model_tags"],
    },
  },
];

async function callTool(name, args) {
  const res = await fetch(`${apiBase()}/api/devices/recall`, {
    method: "POST",
    headers: {
      "content-type": "application/json",
      Authorization: `Bearer ${TOKEN}`,
    },
    body: JSON.stringify({ tool: name, args }),
  });
  if (!res.ok) {
    const body = await res.text().catch(() => "");
    return `recall bridge error (${res.status}): ${body.slice(0, 300)}`;
  }
  const data = await res.json();
  return data.result ?? "";
}

function respond(id, result) {
  process.stdout.write(JSON.stringify({ jsonrpc: "2.0", id, result }) + "\n");
}

function fail(id, code, message) {
  process.stdout.write(JSON.stringify({ jsonrpc: "2.0", id, error: { code, message } }) + "\n");
}

let buffer = "";
process.stdin.on("data", (chunk) => {
  buffer += chunk.toString("utf8");
  let nl;
  while ((nl = buffer.indexOf("\n")) >= 0) {
    const line = buffer.slice(0, nl).trim();
    buffer = buffer.slice(nl + 1);
    if (!line) continue;
    handle(line).catch((err) => {
      // A dead bridge would hang pi's tool call; answer honestly instead.
      fail(null, -32603, `octave-recall-bridge: ${err.message}`);
    });
  }
});

async function handle(line) {
  let msg;
  try {
    msg = JSON.parse(line);
  } catch {
    return; // not JSON-RPC: ignore
  }
  const { id, method, params = {} } = msg;
  switch (method) {
    case "initialize":
      respond(id, {
        protocolVersion: params.protocolVersion ?? "2024-11-05",
        capabilities: { tools: {} },
        serverInfo: { name: "octave-recall-bridge", version: "0.1.0" },
      });
      return;
    case "notifications/initialized":
    case "notifications/cancelled":
      return; // no-ops
    case "ping":
      respond(id, {});
      return;
    case "tools/list":
      respond(id, { tools: TOOLS });
      return;
    case "tools/call": {
      const tool = TOOLS.find((t) => t.name === params.name);
      if (!tool) return fail(id, -32602, `unknown tool: ${params.name}`);
      const text = await callTool(params.name, params.arguments ?? {});
      respond(id, { content: [{ type: "text", text }] });
      return;
    }
    default:
      if (id !== undefined && id !== null) fail(id, -32601, `method not found: ${method}`);
  }
}
