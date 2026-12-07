# Model Capability Probe — Design (Issue #189)

> Branch: `feature/auto-tag-models-from-engine-metadata` · Draft PR: [#191](https://github.com/Svagtlys/Octave/pull/191)
> Approved: 2026-12-07 (brainstorming session, maintainer sign-off per section)
> Depends on: [2026-12-03 Model Tagging System design](2026-12-03-model-tagging-system-design.md) (#14 — ships `ModelTagStore`), [2026-12-06 Model Tag Management design](2026-12-06-model-tag-management-settings-design.md) (#188 — ships the tag routes + `ModelTagsCard`)

## Problem & Scope

The model tag system (#14, #188) is entirely manual: the owner defines every
tag and assigns it to every model by hand. Engines already report capability
metadata — `architecture.input_modalities` (Ollama), `supported_content_types`
(vLLM), `capabilities`/`supports_*` blobs — under dialect keys the OpenAI
adapter already retains (`model_extra`, cf. the `context_window` extraction of
issue #36).

Issue #189 adds the **capability probe**: a best-effort step, triggered by an
owner action (save inference config / fetch models), that derives model tags
from engine metadata through a **documented heuristic map**, creates missing
tag definitions, and unions the derived tags into the stored assignment map.
User edits remain authoritative in the only sense the storage model supports:
the probe is **additive-only** — it never removes a tag.

**In scope:**

- `ModelInfo.extra` — raw dialect metadata passthrough in the adapter.
- `octave/inference/capabilities.py` — pure derivation function + the
  documented heuristic map.
- `octave/inference/probe.py` — `probe_model_tags(models, store) ->
  ProbeReport` (the `mcp/probe.py` posture: reports, never raises).
- Wiring into `PUT /settings/inference` and `GET /settings/inference/models`,
  best-effort; both responses gain `tags_probed` + `tags_derived_for`.
- Frontend: summary line after save/refresh; registry refetch so derived chips
  render through the existing `ModelTagsCard` assignment rows.
- Tests: adapter-fake capability reports, tag synthesis, conflict policy.

**Out of scope:** model-name heuristics; provenance layer / dismiss-per-tag;
non-OpenAI-dialect adapters; staleness sweeps (the probe never removes tags);
tag rename.

## Decisions

| # | Decision | Choice |
|---|----------|--------|
| D1 | Derived defs | The probe auto-creates missing `model_tag_defs` rows with description `"auto-detected from engine metadata"`; an existing def (any description) is never touched. The registry becomes mixed user/derived |
| D2 | Conflict policy | **Additive-only**: `new = existing ∪ derived`, written only when it adds something; the probe never removes a tag. A user deletion holds until the next probe re-adds it (accepted consequence of the flat `{model_id: [tags]}` map — no provenance data) |
| D3 | Vocabulary | `vision`, `tools`, `thinking`, `embedding`, `image_gen`, `audio` — snake_case (`MODEL_TAG_NAME_PATTERN` rejects hyphens). Unrecognized engine keys/values are ignored |
| D4 | Failure posture | **Best effort**: a failed probe never blocks save or refresh. Responses carry `tags_probed: false`; the backend logs one line. The probe is enrichment, not a precondition |
| D5 | UI surfacing | **Plain chips**: derived tags are indistinguishable from user tags once applied. The probe result surfaces as a summary line after save/refresh ("Derived tags for N models") |
| D6 | Architecture | **Approach A**: adapters stay lossless (`extra` passthrough); interpretation lives in one pure module (`capabilities.py`); orchestration in `probe.py`; routes stay thin. Rejected: B — adapters derive tags (violates the lossless-translator rule, scatters the map); C — standalone HTTP probe (duplicates connection/auth logic, breaks the adapter abstraction) |
| D7 | Probe input | `probe_model_tags` takes the **already-fetched** `list[ModelInfo]` — never calls the engine itself. The refresh route already fetched the models; the save route calls `list_models()` once on the new adapter |

## §1 Components

```mermaid
graph LR
    ENGINE[Inference engine] -->|list_models| ADAPTER[OpenAIAdapter]
    ADAPTER -->|ModelInfo + extra| PROBE[probe_model_tags]
    CAPS[capabilities.py derive_model_tags] --> PROBE
    PROBE -->|get/create_tag_def tags_for assign_tags| STORE[ModelTagStore unchanged]
    ROUTES[settings_inference routes] -->|best-effort| PROBE
```

1. **`ModelInfo.extra`** (`octave/inference/types.py`) — `extra: dict[str,
   Any] = Field(default_factory=dict)`, the same channel `CompletionRequest`
   already carries ("backend-specific parameters flow through `extra`").
   `OpenAIAdapter.list_models()` copies each SDK model's `model_extra` into it.
   The adapter interprets nothing — the lossless-translator rule holds. The
   existing `_extract_context_window` behavior is unchanged.

2. **`octave/inference/capabilities.py`** — pure module, no I/O, no session.
   Public surface: `derive_model_tags(model: ModelInfo) -> frozenset[str]`
   plus `DERIVED_TAG_NAMES: frozenset[str]` and the heuristic map (§2) as a
   module-level table + docstring. Deterministic; unit-testable with no
   database or network.

3. **`octave/inference/probe.py`** — mirrors `octave/mcp/probe.py` ("probe
   reports, never raises"):

   ```python
   @dataclass(frozen=True)
   class ProbeReport:
       ok: bool
       models_derived: int          # models that received >= 1 new tag
       defs_created: tuple[str, ...]
       error: str | None

   async def probe_model_tags(
       models: Sequence[ModelInfo], store: ModelTagStore
   ) -> ProbeReport
   ```

   Per model: `derive_model_tags` → for each derived tag, `get_tag_def` miss →
   `create_tag_def(name, description="auto-detected from engine metadata")` →
   `tags_for(model_id)` → union → `assign_tags` **only if the union adds
   something**. The probe never commits (routes own transactions). It catches
   `ModelTagConfigMissing` (and any store error) and returns
   `ok=False, error=str(exc)` instead of raising.

`ModelTagStore`, `InferenceConfigStore`, the registry, and the adapter
contract are otherwise **untouched**.

## §2 The documented heuristic map

Canonical vocabulary (D3): `vision`, `tools`, `thinking`, `embedding`,
`image_gen`, `audio`. Lookups are case-insensitive on both keys and string
values. `capabilities` denotes a list-or-dict value under any of
`capabilities` / `capability` / `supports`.

| Metadata key(s) in `ModelInfo.extra` | Value test | Tag |
|---|---|---|
| `architecture.input_modalities` (list), `architecture.modality` (string, value `"image"`), `supported_content_types` (list) | contains `image` or `vision` | `vision` |
| same modality keys | contains `audio` | `audio` |
| `architecture.output_modalities` (list), `architecture.output_modality` (string), `capabilities` | contains `image` / `image_gen` / `image_generation` | `image_gen` |
| `capabilities`, boolean keys `supports_tools` / `function_calling` / `supports_function_calling` | list contains `tools` / `tool_calling` / `function_calling`, or boolean true | `tools` |
| `capabilities`, boolean keys `supports_thinking` / `thinking` | list contains `thinking` / `reasoning`, or boolean true | `thinking` |
| `capabilities`, keys `object` / `model_type` | list contains `embedding`, or value equals `embedding` | `embedding` |
| `labels` (list, Lemonade dialect) | contains `tool-calling` | `tools` |
| `labels` (list) | contains `embeddings` | `embedding` |
| `labels` (list) | contains `audio-generation` / `tts` / `transcription` | `audio` |
| `labels` (list) | contains `image` / `edit` | `image_gen` |
| `labels` (list) | contains `vision` | `vision` |

Rules:

- Unrecognized keys and values are **ignored**, never raised on (D3).
- Wrong-typed values (non-str, non-list, non-bool where a test expects one)
  are ignored — the same tolerant posture as `_parse_tag_map`.
- `architecture` must be a dict before its sub-keys are read; anything else is
  ignored.
- A model with no recognizable metadata derives zero tags (no write).
- **Model-name heuristics are out of scope**: field-based only; name guessing
  produces false positives on finetune slugs.
- Lemonade's `image` label marks image-**producing** models, so it maps to
  `image_gen` only — never `vision` (the engine spells visual input `vision`).
  The hyphenated label vocabulary (`tool-calling`, `audio-generation`, …) is
  Lemonade-specific; hyphens never appear in the generic `capabilities`
  vocabulary, so the label value sets stay separate (no cross-dialect leakage).

## §3 Route wiring — `routes/settings_inference.py`

Both existing owner-only endpoints gain the probe, best-effort (D4). Routes
own commits; the store is unchanged.

**`PUT /settings/inference` (save):** after the existing commit + hot-swap,
probe through the freshly swapped adapter:

```
upsert config -> commit -> _swap_adapter
try:
    models = await new_adapter.list_models()
    report = await probe_model_tags(models, ModelTagStore(session))
    await session.commit()            # tags_probed: true
except (AdapterError, ModelTagConfigMissing, SQLAlchemyError):
    await session.rollback()          # discard partial probe writes
    log one line                      # tags_probed: false
return 200 always                     # the config save already committed
```

`InferenceConfigResponse` gains `tags_probed: bool` and
`tags_derived_for: int`. The plain `GET /settings/inference` stays
byte-identical (no probe on a config read).

**`GET /settings/inference/models` (refresh):** the models are already
fetched; the probe consumes them before the response is built. Engine
unreachable → 502 exactly as today (the probe never runs, never blocks).
Probe-write failure → `session.rollback()`, log, `tags_probed: false`; the
model list still returns 200. `ModelListResponse` gains the same two fields.

Documented consequence: this GET becomes a **read-with-side-effects** route.
It is owner-only and already doubles as the connection test; the side effect
(additive tag writes) is idempotent — a second refresh with the same engine
state writes nothing (§1.3 union check).

## §4 Data-flow & conflict walk-through

```mermaid
sequenceDiagram
    participant UI as SettingsView
    participant R as settings_inference
    participant A as Adapter
    participant P as probe_model_tags
    participant S as ModelTagStore
    UI->>R: PUT config / GET models
    R->>A: list_models()
    A-->>R: ModelInfo + extra
    R->>P: probe_model_tags(models, store)
    P->>S: get_tag_def / create_tag_def (missing defs)
    P->>S: tags_for -> union -> assign_tags (only if new)
    P-->>R: ProbeReport
    R->>R: commit (or rollback + log on failure)
    R-->>UI: 200 + tags_probed + tags_derived_for
```

Conflict policy (D2) walk-through: user removes `vision` from
`llama-3.1-70b` → stored list loses it → next probe re-derives `vision` from
engine metadata and re-adds it. This is the accepted cost of the flat map with
no provenance column; the alternative (dismiss sets) is D5-rejected as
provenance UI. `resolve_model` (the `tag_lookup` seam, #14) sees derived tags
exactly like manual ones — no change.

## §5 Frontend

- **`lib/api/inferenceSettings.ts`**: `updateInferenceSettings` return type
  gains `tags_probed: boolean; tags_derived_for: number`. `fetchInferenceModels`
  returns `ModelListResult { models: ModelOption[]; tags_probed: boolean;
  tags_derived_for: number }` (single caller — `ModelAssignmentEditor` —
  updated with it).
- **Inference card (save) and `ModelAssignmentEditor` (fetch):** one status
  line from the response — "Derived tags for N models" when
  `tags_probed && tags_derived_for > 0`; "Couldn't derive tags from the
  engine." when `!tags_probed`; nothing when probed with zero new derivations.
- After a probe-bearing fetch, the editor calls `onChanged()` → `ModelTagsCard`
  refetches the registry → derived chips render through the existing assignment
  rows as ordinary `Badge` chips (D5: no provenance styling).

## §6 Errors

No new error classes. The probe reports failures as `ProbeReport.error`
(strings), reusing the `mcp/probe.py` posture. Route-level failures reuse the
existing surface (`AdapterError` → 502 on refresh; probe failures are
`tags_probed: false`, never a 5xx).

## §7 Glossary

- Update **Model tag** (`GLOSSARY.md`): note that tags may originate from the
  capability probe as well as the owner; they remain user-owned assertions
  (additive-only; user edits authoritative until the next probe).
- Add **Capability probe**: the best-effort step, triggered by an owner action
  (save / fetch-models), that derives model tags from engine metadata through
  the documented heuristic map and applies them additively.
  _Avoid_: "auto-tag" (implies unattended — the probe runs only when the owner
  acts), "model capability" as truth (the heuristic map is a guess, not a
  guarantee — the existing Model tag entry already warns against this).

## §8 Testing

- **`tests/inference/test_capabilities.py`** — one test per heuristic-map row;
  each dialect spelling (`architecture.modality`, `input_modalities`,
  `supported_content_types`, `capabilities`, boolean `supports_*` spellings);
  case-insensitivity; unrecognized keys/values ignored; wrong-typed values
  ignored; `architecture` non-dict ignored; empty `extra` → zero tags.
- **`tests/inference/test_probe.py`** — adapter-fake capability reports (issue
  requirement): `FakeAdapter` gains a settable `models` list. Covers: def
  auto-create with the conventional description; existing def never touched
  (user description survives); additive union applied; no write when nothing
  new (stored map byte-identical, `models_derived == 0`);
  `ModelTagConfigMissing` → `ok=False`; **user-deleted derived tag is re-added
  on the second probe** (the D2 consequence, asserted explicitly); multi-model
  probe counts.
- **`tests/routes/test_inference_settings_routes.py`** — `PUT` with a fake
  adapter (registered test adapter or monkeypatched registry) → `tags_probed:
  true` + count; engine failure on save → still 200, `tags_probed: false`,
  config row still saved; `GET /models` happy path → derived tags visible
  through `GET /tags`; probe-write failure → models still returned,
  `tags_probed: false`.
- **`tests/inference/test_openai_adapter.py`** — `extra` passthrough of
  non-standard `model_extra` keys (MockTransport), `context_window` behavior
  unchanged.
- **Frontend vitest** — `inferenceSettings.test.ts`: updated response shapes /
  URLs; `ModelTagsCard.test.tsx` + editor: summary line on probe results,
  silent on zero derivations, `onChanged` refetch after fetch-with-probe.

## Consequences

- `GET /settings/inference/models` is no longer side-effect-free (idempotent,
  owner-only, documented in §3).
- The tag registry gains a second writer (the probe) alongside the owner; def
  creation is check-then-insert with the existing `ModelTagNameTaken` race
  guard — a concurrent owner create is benign (probe sees the row, skips).
- A user who deletes a derived tag sees it return at the next save/refresh
  (D2, accepted; provenance UI is the named successor if this bites).
- `model_tag_defs` rows created by the probe are ordinary defs: deletable via
  the existing confirm-and-force flow; deleting a derived def that the engine
  still reports re-creates it at the next probe.
- Engines that report nothing recognizable derive nothing: the feature is
  invisible until an engine that reports capability metadata (e.g. Ollama or
  vLLM with capability fields) is configured — no regression for current
  deployments.
