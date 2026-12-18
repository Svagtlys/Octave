/**
 * octave-ui-tools — rich interaction primitives for the Octave web UI.
 *
 * `show_form`: multi-field form round-trip. Pi's extension UI has no
 * native form primitive, so the spec travels inside `ui.input`'s
 * placeholder as a JSON envelope ({"__octave_form__": {...}}). The
 * Octave backend recognizes the envelope and upgrades the dialog to
 * method "form"; the web UI renders real fields and answers with the
 * values as one JSON string. Non-Octave hosts see a (honest) JSON blob
 * prompt — pi CLI users are unaffected unless an agent calls this tool.
 */
import { Type } from "@earendil-works/pi-ai";
import { defineTool, type ExtensionAPI } from "@earendil-works/pi-coding-agent";

const FORM_MARKER = "__octave_form__";

const showForm = defineTool({
	name: "show_form",
	label: "Show form",
	description:
		"Ask the user for several pieces of information at once via a structured form rendered in their chat UI. Blocks until submitted or cancelled. Prefer ONE well-labeled form over many sequential questions.",
	parameters: Type.Object({
		title: Type.String({ description: "Form headline shown to the user" }),
		description: Type.Optional(Type.String({ description: "One-line helper text" })),
		fields: Type.Array(
			Type.Object({
				name: Type.String({ description: "snake_case answer key" }),
				label: Type.String({ description: "Human label next to the field" }),
				type: Type.Union([
					Type.Literal("text"),
					Type.Literal("textarea"),
					Type.Literal("select"),
					Type.Literal("checkbox"),
				]),
				options: Type.Optional(
					Type.Array(Type.String(), {
						description: "Choices for type=select (2-6 sensible options)",
					}),
				),
				required: Type.Optional(Type.Boolean({ description: "Default true" })),
				placeholder: Type.Optional(Type.String()),
			}),
			{ minItems: 1, maxItems: 8 },
		),
		submit_label: Type.Optional(Type.String({ description: 'Submit button text, default "Submit"' })),
	}),
	async execute(_id, params, _signal, _onUpdate, ctx) {
		const spec = {
			title: params.title,
			description: params.description,
			fields: params.fields,
			submit_label: params.submit_label ?? "Submit",
		};
		const answer = await ctx.ui.input(params.title, JSON.stringify({ [FORM_MARKER]: spec }));
		if (!answer) {
			return {
				content: [{ type: "text", text: "The user cancelled the form. Do not assume values; ask what they would like to do instead." }],
			};
		}
		let values: Record<string, unknown>;
		try {
			values = JSON.parse(answer);
		} catch {
			return {
				content: [{ type: "text", text: `Form submitted but the answer was not JSON: ${answer.slice(0, 400)}` }],
			};
		}
		return {
			content: [{ type: "text", text: `Form "${params.title}" submitted:\n${JSON.stringify(values, null, 1)}` }],
			details: { ui: "octave.form-result/v1", values },
		};
	},
});

export default function (pi: ExtensionAPI) {
	pi.registerTool(showForm);
}
