/**
 * Small-model compaction for a local Lemonade rig (chunked / map-reduce).
 *
 * Intercepts compaction (auto or /compact) and summarizes the old context with a
 * small local GGUF instead of the big working model. The serialized transcript is
 * walked in token-budgeted segments and reduced one segment at a time into a
 * rolling summary, so the summarizer's context need is bounded by the small
 * model's window — not by the size of the conversation. That is what lets the 4B
 * keep a small `ctx_size` on a box where the big model holds all the RAM.
 *
 * Segment sizes are self-calibrating: the first is deliberately conservative, and
 * every response's `usage.input` (the backend's own prompt_tokens) is used to
 * measure the real chars/token for the next one. Two safety nets remain:
 *   1. the rolling summary handed forward is hard-capped
 *   2. a rejected segment is split in half at a line boundary and retried
 *
 * Falls back to Pi's default compaction if the small model is missing or fails.
 *
 * MUST be kept in sync with the Lemonade pin in recipe_options.json:
 *   "Qwen3-4B-Instruct-2507-GGUF": { "ctx_size": SMALL_MODEL_CTX_TOKENS,
 *     "llamacpp_args": "-fa on -ctk q8_0 -ctv q8_0 --n-predict 4096", ... }
 *
 * NOTE: pi reads extensions at process start — restart pi after editing this file.
 */

import { uuidv7 } from "@earendil-works/pi-ai";
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import { convertToLlm, serializeConversation } from "@earendil-works/pi-coding-agent";

const PROVIDER = "local-model";
const MODEL_CANDIDATES = ["Qwen3-4B-Instruct-2507-GGUF"];

/** The small model's window. Must match `ctx_size` in Lemonade recipe_options.json. */
const SMALL_MODEL_CTX_TOKENS = 49152;
/** Output budget for the final summary pass (intermediate passes use fewer). */
const SUMMARY_MAX_TOKENS = 3072;
const PARTIAL_MAX_TOKENS = 1024;
/** Instruction overhead of one summarization prompt, in tokens. */
const INSTRUCTION_TOKENS = 600;
/**
 * Starting chars/token assumption. Pessimistic on purpose (code, JSON and escaped
 * tool output tokenize worse than prose); measured live after every call, so this
 * only sizes the very first segment.
 */
const INITIAL_CHARS_PER_TOKEN = 2.0;
/** Never trust a measured ratio outside this band. */
const MIN_CHARS_PER_TOKEN = 1.0;
const MAX_CHARS_PER_TOKEN = 6.0;
/** Recursion floor for the overflow retry: never split below this. */
const MIN_CHUNK_CHARS = 4000;
/** Hard cap on the rolling summary carried into the next segment. */
const MAX_ROLLING_CHARS = 12_000;

const SECTIONS = `## Goal
## Constraints & Preferences
## Progress (Done / In Progress / Blocked)
## Key Decisions
## Next Steps
## Critical Context (paths, identifiers, and values needed to continue)`;

function findModel(ctx: any) {
	for (const id of MODEL_CANDIDATES) {
		const model = ctx.modelRegistry.find(PROVIDER, id);
		if (model) return model;
	}
	// Fallback: substring match over the catalogue (IDs may carry paths or suffixes).
	try {
		const all: any[] = ctx.modelRegistry.getAvailable?.() ?? [];
		for (const model of all) {
			if (model.provider === PROVIDER && MODEL_CANDIDATES.some((id) => model.id.includes(id))) {
				return model;
			}
		}
	} catch {
		// fall through
	}
	return undefined;
}

/** How many chars fit in the next segment, given measured cpt and the summary we carry in. */
function segmentChars(cpt: number, rollingChars: number) {
	const reserve = Math.ceil(rollingChars / Math.max(cpt, MIN_CHARS_PER_TOKEN)) + INSTRUCTION_TOKENS;
	const usable = SMALL_MODEL_CTX_TOKENS - PARTIAL_MAX_TOKENS - reserve;
	return Math.max(MIN_CHUNK_CHARS * 2, Math.floor(usable * cpt));
}

function isOverflowError(message: string) {
	return /exceed_context_size_error|exceeds the available context size|context size/i.test(message);
}

async function completeOnce(
	ctx: any,
	model: any,
	prompt: string,
	maxTokens: number,
	signal: AbortSignal | undefined,
): Promise<{ text: string; usage: any }> {
	const response = await ctx.modelRegistry.complete(
		model,
		{ messages: [{ role: "user", content: [{ type: "text", text: prompt }], timestamp: Date.now() }] },
		// Low temperature for summarisation: faithful and repeatable, so the
		// map-reduce stops paraphrasing away exact file paths / identifiers.
		{ maxTokens, signal, cacheRetention: "none", sessionId: uuidv7(), temperature: 0.2 },
	);
	const body = (response.content ?? [])
		.filter((c: any) => c.type === "text")
		.map((c: any) => c.text)
		.join("\n")
		.trim();
	return { text: body, usage: response.usage };
}

/**
 * Fold one segment into `running`. If the backend rejects the request as too
 * large, split the segment at a line boundary and fold each half in turn.
 */
async function fold(
	ctx: any,
	model: any,
	segment: string,
	running: string,
	maxTokens: number,
	signal: AbortSignal | undefined,
	report: (usage: any, promptChars: number) => void,
): Promise<string> {
	const prompt = running
		? `${running}\n\nAppend the next transcript segment to the summary above, merging and de-duplicating. Keep every file path, identifier, decision and open task. Stay under 700 words. Preserve this structure:\n\n${SECTIONS}\n\n<next-segment>\n${segment}\n</next-segment>`
		: `You are a conversation summarizer for a coding agent session. Summarize the transcript below so the agent can continue seamlessly after older messages are removed. Stay under 700 words.\n\nRequired sections:\n${SECTIONS}\n\n<conversation>\n${segment}\n</conversation>`;

	try {
		const res = await completeOnce(ctx, model, prompt, maxTokens, signal);
		report(res.usage, prompt.length);
		return res.text || running;
	} catch (error) {
		const message = error instanceof Error ? error.message : String(error);
		if (signal?.aborted) throw error;
		if (!isOverflowError(message) || segment.length <= MIN_CHUNK_CHARS) throw error;
		// Our token estimate was too optimistic for this content: halve and retry.
		const mid = segment.lastIndexOf("\n", Math.floor(segment.length / 2));
		const splitAt = mid > MIN_CHUNK_CHARS ? mid : Math.floor(segment.length / 2);
		ctx.ui.notify("  segment exceeded the window, splitting and retrying...", "info");
		const first = await fold(ctx, model, segment.slice(0, splitAt), running, maxTokens, signal, report);
		return fold(ctx, model, segment.slice(splitAt), first, maxTokens, signal, report);
	}
}

const num = (v: any) => (typeof v === "number" && Number.isFinite(v) ? v : 0);

/**
 * Aggregate usage across calls. Must yield a complete pi-ai `Usage`: pi's footer
 * reads `usage.cost.total` directly, so a partial object here crashes the TUI.
 * Mirrors pi's own combineUsage().
 */
function combineUsage(a: any, b: any): any {
	return {
		input: num(a?.input) + num(b?.input),
		output: num(a?.output) + num(b?.output),
		cacheRead: num(a?.cacheRead) + num(b?.cacheRead),
		cacheWrite: num(a?.cacheWrite) + num(b?.cacheWrite),
		...(a?.cacheWrite1h !== undefined || b?.cacheWrite1h !== undefined
			? { cacheWrite1h: num(a?.cacheWrite1h) + num(b?.cacheWrite1h) }
			: {}),
		...(a?.reasoning !== undefined || b?.reasoning !== undefined
			? { reasoning: num(a?.reasoning) + num(b?.reasoning) }
			: {}),
		...(a?.imageOutput !== undefined || b?.imageOutput !== undefined
			? { imageOutput: num(a?.imageOutput) + num(b?.imageOutput) }
			: {}),
		totalTokens: num(a?.totalTokens) + num(b?.totalTokens),
		cost: {
			input: num(a?.cost?.input) + num(b?.cost?.input),
			output: num(a?.cost?.output) + num(b?.cost?.output),
			cacheRead: num(a?.cost?.cacheRead) + num(b?.cost?.cacheRead),
			cacheWrite: num(a?.cost?.cacheWrite) + num(b?.cost?.cacheWrite),
			total: num(a?.cost?.total) + num(b?.cost?.total),
			totalFromProvider: a?.cost?.totalFromProvider === true && b?.cost?.totalFromProvider === true,
		},
	};
}

/** File lists pi would normally carry; extension-provided summaries must append their own. */
function fileBlocks(preparation: any): string {
	try {
		const read = new Set<string>();
		const modified = new Set<string>();
		for (const op of preparation.fileOps ?? []) {
			const path = op?.path ?? op?.file;
			if (!path) continue;
			if (op.toolName === "edit" || op.type === "modified" || op.modified) modified.add(path);
			else read.add(path);
		}
		for (const p of preparation.details?.readFiles ?? []) read.add(p);
		for (const p of preparation.details?.modifiedFiles ?? []) modified.add(p);
		let out = "";
		if (read.size) out += `\n\n<read-files>\n${[...read].join("\n")}\n</read-files>`;
		if (modified.size) out += `\n\n<modified-files>\n${[...modified].join("\n")}\n</modified-files>`;
		return out;
	} catch {
		return "";
	}
}

export default function (pi: ExtensionAPI) {
	pi.on("session_before_compact", async (event, ctx) => {
		const model = findModel(ctx);
		if (!model) return; // default compaction

		const { preparation, signal } = event as any;
		const { messagesToSummarize, turnPrefixMessages, tokensBefore, firstKeptEntryId, previousSummary } =
			preparation;
		const allMessages = [...messagesToSummarize, ...(turnPrefixMessages ?? [])];
		if (allMessages.length === 0) return;

		const text = serializeConversation(convertToLlm(allMessages));
		ctx.ui.notify(
			`Compacting with ${model.id}: ${tokensBefore?.toLocaleString?.() ?? "?"} tokens, ` +
				`${(text.length / 1000).toFixed(0)}k chars through a ${SMALL_MODEL_CTX_TOKENS.toLocaleString()} window`,
			"info",
		);

		let totalUsage: any = undefined;
		let sawUsage = false;
		let cpt = INITIAL_CHARS_PER_TOKEN;
		let done = 0;
		const report = (usage: any, promptChars: number) => {
			if (usage) {
				totalUsage = combineUsage(totalUsage, usage);
				sawUsage = true;
				// The backend's own prompt_tokens is the ground truth for this content.
				if (num(usage.input) > 0) {
					const measured = promptChars / usage.input;
					if (measured >= MIN_CHARS_PER_TOKEN && measured <= MAX_CHARS_PER_TOKEN) cpt = measured;
				}
			}
			done++;
		};

		try {
			let running = previousSummary
				? `Previous session summary (revise it against the transcript below):\n\n${previousSummary}`.slice(
						-MAX_ROLLING_CHARS,
					)
				: "";

			let pos = 0;
			let pass = 0;
			while (pos < text.length) {
				if (signal?.aborted) return;
				const size = segmentChars(cpt, running.length);
				let end = Math.min(text.length, pos + size);
				// Snap to the next line break when it's close, so segments never start mid-line.
				if (end < text.length) {
					const nl = text.indexOf("\n", end);
					if (nl !== -1 && nl - end < size * 0.12) end = nl + 1;
				}
				const segment = text.slice(pos, end);
				pos = end;
				const last = pos >= text.length;
				const maxTokens = pass === 0 && last ? SUMMARY_MAX_TOKENS : last ? SUMMARY_MAX_TOKENS : PARTIAL_MAX_TOKENS;
				if (text.length > size) ctx.ui.notify(`  summarizing ${((pos / text.length) * 100).toFixed(0)}%...`, "info");
				running = await fold(ctx, model, segment, running, maxTokens, signal, report);
				if (running.length > MAX_ROLLING_CHARS) running = running.slice(-MAX_ROLLING_CHARS);
				pass++;
			}

			if (!running.trim()) {
				if (!signal?.aborted) ctx.ui.notify("Small-model summary was empty; using default compaction", "warning");
				return;
			}

			return {
				compaction: {
					summary: running + fileBlocks(preparation),
					firstKeptEntryId,
					tokensBefore,
					usage: sawUsage ? totalUsage : undefined,
				},
			};
		} catch (error) {
			const message = error instanceof Error ? error.message : String(error);
			if (!signal?.aborted) ctx.ui.notify(`Small-model compaction failed (${message}); using default`, "warning");
			return; // default compaction
		}
	});
}
