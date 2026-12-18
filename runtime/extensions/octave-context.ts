/**
 * octave-context — inject Octave's standing "life context" into every pi run.
 *
 * Reads `octave-context.json` from PI_CODING_AGENT_DIR (rendered by the
 * Octave backend from vault rows: identity, preferences, standing prompts).
 * Hooks `before_agent_start` and adds the content as a named prompt
 * SECTION: pi diffs sections against what the model already has and sends
 * only a patch when the content actually changes, so re-rendered-but-
 * unchanged context costs nothing.
 *
 * Skills are NOT handled here — vault skills are projected to native
 * SKILL.md dirs and discovered by pi itself.
 */
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import { existsSync, readFileSync, statSync } from "node:fs";
import { join } from "node:path";

type ContextDoc = {
  identity?: { displayName?: string; handle?: string };
  preferences?: { name: string; content: string }[];
  prompts?: { name: string; content: string }[];
};

let cache: { path: string; mtimeMs: number; body: string | null } | null = null;

function contextFile(): string | null {
  const dir =
    process.env.PI_CODING_AGENT_DIR || join(process.env.HOME ?? "", ".pi", "agent");
  const path = join(dir, "octave-context.json");
  return existsSync(path) ? path : null;
}

/** Render the section body (pi wraps it in XML tags keyed by section). */
function render(doc: ContextDoc): string {
  const parts: string[] = [];
  const id = doc.identity;
  if (id?.displayName || id?.handle) {
    parts.push(`You work for ${id.displayName ?? id.handle}${id.handle && id.displayName ? ` (@${id.handle})` : ""}. This is your primary user.`);
  }
  if (doc.preferences?.length) {
    parts.push(
      "## Preferences\n" +
        doc.preferences.map((p) => `- **${p.name}**: ${p.content}`).join("\n"),
    );
  }
  if (doc.prompts?.length) {
    parts.push(
      "## Standing instructions\n" +
        doc.prompts.map((p) => `- **${p.name}**: ${p.content}`).join("\n"),
    );
  }
  parts.push(
    "For older history and object-location questions (“where did I put…”), use the recall tools if available.",
  );
  return parts.join("\n\n");
}

function loadBody(): string | null {
  const path = contextFile();
  if (!path) return null;
  try {
    const mtimeMs = statSync(path).mtimeMs;
    if (cache && cache.path === path && cache.mtimeMs === mtimeMs) return cache.body;
    const doc = JSON.parse(readFileSync(path, "utf8")) as ContextDoc;
    const body = render(doc);
    cache = { path, mtimeMs, body };
    return body;
  } catch {
    cache = { path, mtimeMs: 0, body: null };
    return null;
  }
}

export default function (pi: ExtensionAPI) {
  pi.on("before_agent_start", async (event) => {
    const body = loadBody();
    if (!body) return undefined;
    // In-place mutation is the supported pattern for chained prompt edits
    // (docs/extensions.md: later before_agent_start handlers see it; pi
    // diffs sections and sends only a patch on change).
    const opts = event.systemPromptOptions;
    if (!opts) return undefined;
    opts.sections = { ...(opts.sections ?? {}), "octave-context": body };
    return undefined;
  });
}
