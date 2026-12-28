// Build-time patch: pi-local-models 0.2.0 (pinned) → see Lemonade labels.
//
// Lemonade's /v1/models reports input modalities ONLY in `labels`
// (e.g. ["coder","vision","tool-calling"]); the extension's
// reportedInputModalities() reads capabilities / input_modalities /
// architecture.input_modalities — never labels — so every Lemonade
// model registers as text-only and pi refuses images on vision models.
//
// This script edits the installed extension in place. Anchors are exact
// strings; a missing anchor FAILS THE BUILD (loud, not silently-wrong).
// Keep in sync with the exact version in npm/package.json.
const fs = require('node:fs');

const FILE = process.argv[2] || '/opt/npm/node_modules/pi-local-models/extensions/local-models.ts';
const src = fs.readFileSync(FILE, 'utf8');

const edits = [
  {
    // Teach the ServerModel shape about labels.
    from: `interface ServerModel {
    id?: string;`,
    to: `interface ServerModel {
    /** Lemonade reports modalities/tags here only (octave patch). */
    labels?: unknown[];
    id?: string;`,
  },
  {
    // Count vision/image labels as reported modalities.
    from: `    return [
        ...(model.input_modalities ?? []),
        ...(model.architecture?.input_modalities ?? []),
        ...fromCapabilities,
    ];`,
    to: `    const fromLabels = Array.isArray(model.labels)
        ? model.labels.filter((label) => label === "image" || label === "vision")
        : [];
    return [
        ...(model.input_modalities ?? []),
        ...(model.architecture?.input_modalities ?? []),
        ...fromCapabilities,
        ...fromLabels,
    ];`,
  },
  {
    // Lemonade reports context_length ONLY on the per-model DETAIL endpoint
    // (/v1/models/<id>), never in the /v1/models collection. The Ollama
    // /api/show fallback 404s on Lemonade (and is url-doubled to
    // /api/api/show). Without this, every model falls through to
    // DEFAULT_CTX_WINDOW=128000 and pi's auto-compaction triggers at the
    // wrong threshold (too late for small models -> 400 overflow; too early
    // for the 262k recipe). Fetch the real window from the detail endpoint.
    from: `        if (!id || hasContext(model)) continue;
        const info = (await openAiApiCall(config, "/api/show", "POST", { name: id }, signal).catch(() => undefined)) as`,
    to: `        if (!id || hasContext(model)) continue;
        // octave patch: Lemonade reports TOTAL ctx-size; each --parallel slot gets
        // total/parallel, the real per-agent window pi must not exceed.
        const detail = (await openAiApiCall(config, \`/v1/models/\${encodeURIComponent(id)}\`, "GET", undefined, signal).catch(() => undefined)) as
            { context_length?: number; recipe_options?: { llamacpp_args?: string } } | undefined;
        const total = detail?.context_length;
        if (typeof total === "number" && total > 0) {
            const pm = /--parallel\\s+(\\d+)/.exec(String(detail?.recipe_options?.llamacpp_args ?? ""));
            const par = pm ? Math.max(1, parseInt(pm[1], 10)) : 1;
            model.context_length = Math.floor(total / par);
            continue;
        }
        const info = (await openAiApiCall(config, "/api/show", "POST", { name: id }, signal).catch(() => undefined)) as`,
  },
];

let out = src;
for (const { from, to } of edits) {
  if (!out.includes(from)) {
    console.error(`FATAL: anchor not found in ${FILE}:\n---\n${from}\n---`);
    process.exit(1);
  }
  out = out.replace(from, to);
}
fs.writeFileSync(FILE, out);
console.log('pi-local-models patched: labels → input modalities; Lemonade detail-endpoint context probe');
