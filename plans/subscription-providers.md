# Subscription providers (Anthropic / OpenAI / more) + seamless switching

Status: research complete, awaiting build slot (after ADR-0006 M1).
Date: 2026-08-11. Harness: pi 1.10 (`pi-coding-agent`), Octave `pi-runtime` branch.

## What pi 1.10 gives us (the ceiling for Octave)

**Officially supported subscriptions** (docs/subscriptions.md) — `/login` flows,
credentials in `<agent-dir>/auth.json`, auto-renewal where the provider allows:

| Plan | Provider id(s) | Connect | Renewal |
|---|---|---|---|
| ChatGPT (Go/Plus/Pro/Business) | `openai` (Sign in with ChatGPT) | browser/URL paste | automatic |
| ChatGPT Codex models | `openai-codex` | browser/URL paste | automatic |
| GitHub Copilot | `github-copilot` | device code | automatic |
| Google AI Ultra | `google-ai-ultra` | browser | **7-day expiry** |
| SuperGrok/X Premium, Kimi, Meta, Z.AI, Qwen/Xiaomi token plans | various | sign-in or API key | varies (Meta manual) |

> **UPDATE 2026-12-21 — this is now a solved problem upstream.** `pi-claude-pro`
> (pi.dev/npm, MIT, HugoLopes45/pi-extensions) turns a Claude Pro/Max/Ultra plan
> into working pi models with **no API key and no Claude Code install**: every
> request is sent with the Claude Code identity (user-agent, `x-app`, session
> header, billing block), claims a pinned CC version (auto-retries the version
> Anthropic names in an error), moves Pi's `<docs>` block out of the system
> prompt (so Anthropic doesn't bill extra usage), shows 5h/weekly usage in the
> footer, and leaves API-key traffic untouched. Pi's built-in Anthropic OAuth
> login still does the token dance. Related: `pi-claude-oauth` (same author,
> requires a local `claude --version`), `@gotgenes/pi-anthropic-auth`,
> `@justjoshn/pi-anthropic-oauth-v2` — pi-claude-pro is the most complete.
> Octave integration: bake `pi install npm:pi-claude-pro` into the pi-home
> template; auth.json stays per-user (already true); surface a login-paste
> flow in Appendix → providers (the OAuth URL dance happens in the user's
> browser, token lands in their pi home). Same ToS/server-contract caveats
> below — flag it **experimental** in the UI, off by default, one toggle.

**Anthropic Claude Pro/Max: NOT a supported subscription in pi** (upstream) —
bridged by `pi-claude-pro`, see update above.
(Original analysis kept below for the record.)
pi accepts `ANTHROPIC_API_KEY` (API billing) and recognizes
`ANTHROPIC_OAUTH_TOKEN` (docs/providers.md:71) — so a Claude-plan OAuth
token (`claude setup-token`, `sk-ant-oat…`) mechanically works and pi will
list Anthropic models. But: not an official login flow, tokens expire
(~1y), no auto-renew, and third-party use of Claude-plan OAuth is a ToS
gray zone (sanctioned for Claude Code, not blessed for other harnesses).
**Recommendation: support Anthropic via API key (clean) + optional
"advanced" OAuth-token paste (honest disclaimer in UI, off by default).**

**Seamless switching is already real**: pi's `set_model` RPC switches
provider+model mid-session; replay across providers is a first-class
concept (`model_change` entries). Octave already exposes
`pi_set_model` on the WS (websocket/connection.py) and uses it for
Lemonade recipe swaps — subscription models ride the SAME path.

**Bonus — virtual models** (docs/virtual-models.md): pi can register a
router (`router/auto`) that picks anthropic/codex/local per request,
with per-message dispatch recorded. Phase-3 option for true "seamless"
policy routing instead of manual picking.

## Why Octave's architecture already fits

- Per-user pi homes (`home_root/<user_id>/`, mode 0700) ⇒ `auth.json`
  is **per-user by construction**: each user connects their own
  ChatGPT/Claude plan, isolated from other Octave users. No new
  credential store needed — auth.json IS the store, same as pi TUI.
- `PihomeRenderer` owns home contents; auth.json must be in its
  "machine-written, diff-safe" set (like local-models.json), NOT
  clobbered by template refresh — verify/implement preserve rule.
- Model catalog (`model_catalog.list_models_via_pi`) asks a throwaway
  pi that pi "can actually run" — render the throwaway home **with the
  owner's auth.json** and plan models (with `[openai-codex]` tags)
  appear in the picker for free.
- Spawn env already layers: base_env(os.environ) + pihome.env() —
  no env injection needed for auth.json-based providers; keep
  ANTHROPIC_OAUTH_TOKEN support for the advanced path via
  `pihome.env()` (written by the settings route, 0700).

## Security & honesty constraints

- auth.json contents must never appear in any API response; status =
  connected/provider/expires-only (read the JSON's shape, return redacted).
- Device runners (`kind=device`): the pi runs on the laptop with
  `...process.env` passthrough (host/src/cli.js) — the laptop user's
  creds, NOT the Octave user's. Device sessions should show only
  Lemonade + explicitly-synced keys, or the user signs in on-device.
  Decide: sync auth.json into the device bundle opt-in (it's the same
  human's credential on their own machine) — default OFF.
- Claude-plan OAuth: UI label "Anthropic subscription token (unofficial
  route — Anthropic's ToS only sanctions Claude Code; use an API key for
  guaranteed use)". Their call, like jailbreak-recipe honesty elsewhere.

## Build plan (phased, each phase shippable)

**S1 — auth.json plumbing + token-paste login (MVP, ~1 day)**
1. Renderer: preserve `auth.json` across renders; add to home layout docs.
2. `settings` route `POST /inference/auth` `{provider, kind: api_key|oauth_token, value}`
   → write user-home auth.json entry (merge, 0600); `GET /inference/auth`
   → redacted status per provider (provider id, kind, expiry if known).
   Covers: ANTHROPIC_API_KEY-style keys, Kimi/Z.AI/Qwen/Xiaomi, and the
   Anthropic `sk-ant-oat` paste (pi reads api keys from auth.json — verify
   `ANTHROPIC_OAUTH_TOKEN`-equivalent entry shape in auth.json vs env;
   env route is the guaranteed one).
3. Catalog: throwaway home includes owner auth.json + env from settings;
   plan models flow into the existing picker. `/model <id>` (pi_set_model)
   switches sub↔local. Cache-loss note identical to recipe switches.

**S2 — interactive sign-in relay (~1–2 days)**
`pi login <provider>` inside a pty on the server, with
`PI_CODING_AGENT_DIR=<user home>`: parse the sign-in URL/device code from
output → show in the S2 Settings wizard ("open this link, paste the final
URL back") → feed stdin → pi writes auth.json itself, we never touch the
tokens. Headless-safe (docs/subscriptions.md explicitly supports paste).
Covers ChatGPT/Codex/Copilot/Google first-class. Expiry warnings from the
provider metadata (Google 7d, Meta manual).

**S3 — model policy polish (later)**
- Grouped picker: `Local (Lemonade) · ChatGPT · Claude · …` with a
  per-group availability dot (auth + server reachable).
- Optional `octave/auto` virtual model (extension): route by task class
  (chat → local 30B, hard reasoning → codex, long-doc → max-ctx) with a
  visible dispatch line in the transcript; ADR-worthy — routing hides
  cost/latency differences, needs the "process visibility" treatment.
- Per-session default provider (session column, not global).

## Open questions for the user

1. Which provider first — ChatGPT/Codex (official, sign-in relay worth
   building) or Anthropic API key (trivially S1)?
2. Claude-plan OAuth token: include with disclaimer, or hold at API-key-only?
3. Device runners: sync subscription auth into device bundles (opt-in),
   or laptop-only-local?

## Not in scope

- Lemonade changes (stays the default/cheap tier).
- Anthropic workload-identity federation (enterprise, docs/providers.md:73).
- Usage accounting per plan (providers don't expose it consistently).
