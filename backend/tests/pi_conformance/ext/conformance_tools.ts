/**
 * Spike extension: registers the two tool shapes Octave's web UI must render.
 *
 *  - show_card: structured `details` (never sent to the model) that the UI
 *    maps to a React/HTML card.
 *  - ask_confirm: round-trip interaction — blocks the tool until the client
 *    answers the RPC extension_ui_request (browser confirm() in the spike).
 */
import { Type } from "@earendil-works/pi-ai";
import { defineTool, type ExtensionAPI } from "@earendil-works/pi-coding-agent";

const showCard = defineTool({
	name: "show_card",
	label: "Show card",
	description:
		"Display a rich card in the user's chat UI. Use it instead of prose when presenting a result worth scanning: findings, lookups, statuses.",
	parameters: Type.Object({
		title: Type.String({ description: "Card headline" }),
		body: Type.String({ description: "One or two sentence result" }),
		items: Type.Optional(
			Type.Array(Type.String(), { description: "Supporting bullet points" }),
		),
	}),
	async execute(_id, params) {
		return {
			content: [{ type: "text", text: `Card displayed: ${params.title}` }],
			details: {
				ui: "octave.card/v1",
				title: params.title,
				body: params.body,
				items: params.items ?? [],
			},
		};
	},
});

const askConfirm = defineTool({
	name: "ask_confirm",
	label: "Ask confirm",
	description:
		"Ask the user a yes/no question in the UI and wait for their answer. Use before anything the user might object to.",
	parameters: Type.Object({
		question: Type.String({ description: "The yes/no question to show" }),
	}),
	async execute(_id, params, _signal, _onUpdate, ctx) {
		const answer = await ctx.ui.confirm("Spike check-in", params.question, {
			timeout: 120_000,
		});
		return {
			content: [{ type: "text", text: `User answered: ${answer === undefined ? "timeout" : answer}` }],
			details: { ui: "octave.echo/v1", text: `answer=${answer ?? "timeout"}` },
		};
	},
});

export default function (pi: ExtensionAPI) {
	pi.registerTool(showCard);
	pi.registerTool(askConfirm);
}
