"""Inference settings HTTP surface (Phase 5: pi-backed).

GET is readable by any authenticated user; writes and model fetching are
owner-only (instance-wide infrastructure — the auth spec's "uniform
feature access" does not extend to engine control). The stored API key
never leaves the backend: responses carry only ``api_key_set`` — no key
material, not even a last-4 hint.

What changed with the pi swap: Octave no longer *drives* an inference
engine. This row is configuration with two read-side consumers — the
``local-models.json`` projection into pi homes (runtime ``_project_context``)
and session summaries' chat endpoint. ``GET /models`` is answered by a
throwaway pi RPC process (``pi_bridge.model_catalog``): the list is what
the runtime can actually run, including local-models discovery.
Embedding/audio models live outside pi's catalog by construction (recall
talks to Lemonade directly via its own env) — they intentionally no
longer surface here.

Routes own commits (deps compose ``get_db_session``). Test seam:
``app.state.pi_model_catalog`` (async callable ``() -> list[dict]``)
overrides the pi spawn for /models + probes.
"""

from __future__ import annotations

import logging
import os
import time
from typing import Annotated, Any, Literal

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, HttpUrl
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from octave.auth.deps import get_current_user, require_owner
from octave.db.deps import get_db_session
from octave.db.inference_store import InferenceConfigStore, InferenceSettings
from octave.db.model_tags import (
    MODEL_TAG_NAME_PATTERN,
    ModelTagConfigMissing,
    ModelTagInUse,
    ModelTagInvalidName,
    ModelTagNameTaken,
    ModelTagStore,
    ModelTagUndefined,
    probe_model_tags,
)
from octave.db.models import User
from octave.pi_bridge.model_catalog import ModelCatalogError

__all__ = ["router"]

router = APIRouter(prefix="/settings/inference", tags=["settings"])

logger = logging.getLogger(__name__)

SUPPORTED_ADAPTERS = ["openai"]
"""The settings dropdown. The pi runtime speaks OpenAI-compatible APIs
(and whatever pi itself supports); this list exists so the UI control
keeps its shape — the value lands in a config row, not in a registry."""


class InferenceConfigResponse(BaseModel):
    source: Literal["db", "env"]
    adapter: str
    base_url: str
    default_model: str | None
    api_key_set: bool


class AdapterListResponse(BaseModel):
    adapters: list[str]


class ModelOption(BaseModel):
    id: str
    owned_by: str | None = None
    input: list[str] = Field(default_factory=lambda: ["text"])
    """Modalities pi registered for this model ("text", "image"). Drives
    whether the composer may attach images."""
    labels: list[str] = Field(default_factory=list)
    """Engine-reported labels (Lemonade vocabulary: ``coder``, ``vision``,
    ``mtp``, …) — empty for engines that don't report them. Display-only:
    the canonical tag system lives in ``model_tags``."""


class ModelListResponse(BaseModel):
    models: list[ModelOption]
    tags_probed: bool = False
    tags_derived_for: int = 0


class UpdateInferenceConfigRequest(BaseModel):
    adapter: str
    base_url: HttpUrl
    default_model: str | None = None
    api_key: str | None = None
    clear_api_key: bool = False


class InferenceConfigUpdateResponse(InferenceConfigResponse):
    tags_probed: bool
    tags_derived_for: int
    default_model_known: bool | None = None
    """False: the saved default is not in the engine's catalog (the probe
    saw the engine, the name just doesn't exist there). None: the probe
    could not reach the engine — unknown, not a verdict. Non-blocking
    either way (spec #189 D4); the UI warns."""


def _to_response(
    entry, *, source: Literal["db", "env"]
) -> InferenceConfigResponse:
    return InferenceConfigResponse(
        source=source,
        adapter=entry.adapter,
        base_url=entry.base_url,
        default_model=entry.default_model,
        api_key_set=bool(entry.api_key),
    )


@router.get("")
async def get_inference_config(
    user: Annotated[User, Depends(get_current_user)],
    session: AsyncSession = Depends(get_db_session),
) -> InferenceConfigResponse:
    """The saved row when present; otherwise the env bootstrap config
    (shape-identical, ``source: "env"``)."""
    entry = await InferenceConfigStore(session).get()
    if entry is not None:
        return _to_response(entry, source="db")
    env = InferenceSettings()
    return InferenceConfigResponse(
        source="env",
        adapter=env.adapter,
        base_url=env.base_url,
        default_model=env.default_model,
        api_key_set=bool(env.api_key),
    )


@router.get("/adapters")
async def list_adapters(
    user: Annotated[User, Depends(get_current_user)],
) -> AdapterListResponse:
    """Adapter names for the dropdown (read-only, no secrets)."""
    return AdapterListResponse(adapters=SUPPORTED_ADAPTERS)


async def _catalog(request: Request, owner_id: str) -> list[dict]:
    """pi's model catalog for the acting owner, via the runtime.

    Test seam: ``app.state.pi_model_catalog`` (async callable) replaces
    the spawn entirely. Raises ``ModelCatalogError`` for every failure —
    the /models route maps it to HTTP (503 no-runtime, 502 otherwise);
    probe call sites swallow it (best-effort, spec #189 D4).
    """
    custom = getattr(request.app.state, "pi_model_catalog", None)
    if custom is not None:
        return await custom()
    runtime = getattr(request.app.state, "pi_runtime", None)
    if runtime is None:
        raise ModelCatalogError("pi runtime not enabled; cannot list models")
    return await runtime.list_models(owner_id)


async def _engine_raw_models(
    request: Request, session: AsyncSession
) -> dict[str, dict[str, Any]]:
    """Raw ``GET {base_url}/models`` from the configured engine, keyed by
    id. pi's catalog speaks pi's ModelInfo and drops everything else —
    incl. Lemonade's ``labels`` (``coder``, ``mtp``, ``vision``…) that
    ``derive_model_tags`` is built to read. Best-effort by design: any
    failure yields ``{}`` and the catalog answers unenriched.

    Self-signed LAN certs are the norm here — same stance as the recall
    embedding client — so verification is off unless
    ``OCTAVE_ENGINE_VERIFY_TLS=1``. Test seam: ``app.state.engine_raw_catalog``
    (async callable ``() -> list[dict]``).
    """
    custom = getattr(request.app.state, "engine_raw_catalog", None)
    if custom is not None:
        items = await custom()
    else:
        from octave.db.models import InferenceConfig

        row = await session.get(InferenceConfig, "default")
        if row is None or not row.base_url:
            return {}
        headers = {"Authorization": f"Bearer {row.api_key}"} if row.api_key else {}
        verify = os.environ.get("OCTAVE_ENGINE_VERIFY_TLS", "0") == "1"
        try:
            async with httpx.AsyncClient(verify=verify, timeout=10.0) as client:
                r = await client.get(
                    f"{row.base_url.rstrip('/')}/models", headers=headers
                )
            r.raise_for_status()
            payload = r.json()
        except (httpx.HTTPError, ValueError):
            logger.warning(
                "engine raw catalog fetch failed; no metadata enrichment",
                exc_info=True,
            )
            return {}
        items = payload.get("data") or payload.get("models") or []
    return {
        str(m["id"]): m for m in items if isinstance(m, dict) and m.get("id")
    }


def _merge_engine_meta(
    models: list[dict], raw: dict[str, dict[str, Any]]
) -> list[dict]:
    """Join engine metadata UNDER pi's catalog entries: pi fields win
    (contextWindow & co. went through pi's normalization); engine-only
    keys (labels, size, checkpoints) pass through for the derivation. No
    raw entry -> the pi entry untouched; pi never invents entries."""
    if not raw:
        return models
    return [{**raw.get(str(m.get("id")), {}), **m} for m in models]


def _labels_of(model: dict) -> list[str]:
    labels = model.get("labels")
    if not isinstance(labels, list):
        return []
    return sorted({s for s in map(str, labels) if s})


async def _run_probe(
    request: Request,
    session: AsyncSession,
    models: list[dict] | None = None,
    *,
    owner_id: str = "octave-settings",
) -> tuple[bool, int]:
    """Best-effort capability probe (spec #189 D4): returns
    ``(tags_probed, tags_derived_for)``. Never raises; partial writes are
    rolled back. ``models``: reuse a fetched catalog (refresh path — the
    /models route already engine-enriched it) or fetch a fresh one
    through pi + engine metadata (save path)."""
    try:
        if models is None:
            models = _merge_engine_meta(
                await _catalog(request, owner_id),
                await _engine_raw_models(request, session),
            )
        report = await probe_model_tags(models, ModelTagStore(session))
        await session.commit()
        return report.ok, report.models_derived
    except (ModelCatalogError, SQLAlchemyError):
        await session.rollback()
        logger.warning("capability probe failed", exc_info=True)
        return False, 0


@router.put("")
async def put_inference_config(
    body: UpdateInferenceConfigRequest,
    request: Request,
    user: Annotated[User, Depends(require_owner)],
    session: AsyncSession = Depends(get_db_session),
) -> InferenceConfigUpdateResponse:
    """Save the singleton config row.

    No live connection to swap anymore: pi homes pick the new base_url
    at their next spawn (``local-models.json`` projection). The
    capability probe runs best-effort after the save against a fresh pi
    catalog — a failed probe never blocks the save (spec #189 D4)."""
    if body.adapter not in SUPPORTED_ADAPTERS:
        raise HTTPException(
            status_code=400,
            detail=f"unknown adapter {body.adapter!r}; "
            f"supported: {', '.join(SUPPORTED_ADAPTERS)}",
        )
    entry = await InferenceConfigStore(session).upsert(
        adapter=body.adapter,
        base_url=str(body.base_url),
        default_model=body.default_model,
        api_key=body.api_key or None,
        clear_api_key=body.clear_api_key,
    )
    await session.commit()
    # One catalog fetch feeds both the capability probe and the default
    # model sanity check (below); engine-down must never block the save.
    default_model_known: bool | None = None
    models: list[dict] | None = None
    try:
        models = _merge_engine_meta(
            await _catalog(request, user.id),
            await _engine_raw_models(request, session),
        )
        if body.default_model:
            default_model_known = any(m.get("id") == body.default_model for m in models)
    except (ModelCatalogError, SQLAlchemyError):
        models = None
    tags_probed, tags_derived_for = await _run_probe(
        request, session, models, owner_id=user.id
    )
    return InferenceConfigUpdateResponse(
        **_to_response(entry, source="db").model_dump(),
        tags_probed=tags_probed,
        tags_derived_for=tags_derived_for,
        default_model_known=default_model_known,
    )


@router.get("/models")
async def list_inference_models(
    request: Request,
    user: Annotated[User, Depends(require_owner)],
    session: AsyncSession = Depends(get_db_session),
) -> ModelListResponse:
    """The model catalog as pi sees it (throwaway pi RPC; also serves as
    the connection test — pi failing to reach its engine surfaces as
    pi's error, mapped to 502 here).

    Read-with-side-effects (spec #189 §3): the fetched catalog feeds the
    capability probe before responding — idempotent, owner-only."""
    try:
        models = _merge_engine_meta(
            await _catalog(request, user.id),
            await _engine_raw_models(request, session),
        )
    except ModelCatalogError as exc:
        detail = str(exc)
        code = 503 if "not enabled" in detail else 502
        raise HTTPException(status_code=code, detail=detail) from exc
    tags_probed, tags_derived_for = await _run_probe(
        request, session, models, owner_id=user.id
    )
    return ModelListResponse(
        models=[
            ModelOption(
                id=str(m.get("id", "")),
                owned_by=m.get("provider"),
                input=[s for s in (m.get("input") or ["text"]) if isinstance(s, str)],
                labels=_labels_of(m),
            )
            for m in models
        ],
        tags_probed=tags_probed,
        tags_derived_for=tags_derived_for,
    )


# -- model tags (issue #188) --------------------------------------------------


class ModelTagDefResponse(BaseModel):
    name: str
    description: str | None


class TagRegistryResponse(BaseModel):
    tags: list[ModelTagDefResponse]
    assignments: dict[str, list[str]]
    config_saved: bool


async def _assignments_map(store: ModelTagStore) -> dict[str, list[str]]:
    """Stored ``{model_id: [tags]}`` map, read via the store's public surface."""
    result: dict[str, list[str]] = {}
    for model_id in await store.models_by_tag():
        result[model_id] = sorted(await store.tags_for(model_id=model_id))
    return result


@router.get("/tags")
async def get_model_tags(
    user: Annotated[User, Depends(get_current_user)],
    session: AsyncSession = Depends(get_db_session),
) -> TagRegistryResponse:
    """Tag registry + stored assignment map + whether a config row exists.

    Read paths never raise: a missing config yields an empty assignment map and
    ``config_saved: false`` (writes need a saved config — spec #14 §2)."""
    store = ModelTagStore(session)
    defs = await store.list_tag_defs()
    assignments = await _assignments_map(store)
    config_saved = await InferenceConfigStore(session).get() is not None
    return TagRegistryResponse(
        tags=[
            ModelTagDefResponse(name=d.name, description=d.description) for d in defs
        ],
        assignments=assignments,
        config_saved=config_saved,
    )


class CreateTagRequest(BaseModel):
    name: str = Field(pattern=MODEL_TAG_NAME_PATTERN)
    description: str | None = None


@router.post("/tags", status_code=201)
async def create_model_tag(
    body: CreateTagRequest,
    user: Annotated[User, Depends(require_owner)],
    session: AsyncSession = Depends(get_db_session),
) -> ModelTagDefResponse:
    """Register one tag. Name pattern enforced by the request model (422 before
    the store); duplicate name is a 409."""
    try:
        row = await ModelTagStore(session).create_tag_def(
            name=body.name, description=body.description
        )
    except ModelTagNameTaken as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ModelTagInvalidName as exc:  # defence in depth; pattern pre-validates
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    await session.commit()
    return ModelTagDefResponse(name=row.name, description=row.description)


class UpdateTagRequest(BaseModel):
    description: str | None = None


@router.patch("/tags/{name}")
async def update_model_tag(
    name: str,
    body: UpdateTagRequest,
    user: Annotated[User, Depends(require_owner)],
    session: AsyncSession = Depends(get_db_session),
) -> ModelTagDefResponse:
    """Description-only edit (no rename — spec #14 D2). Absent name → 404."""
    row = await ModelTagStore(session).update_tag_def(
        name, description=body.description
    )
    if row is None:
        raise HTTPException(status_code=404, detail="model tag not found")
    await session.commit()
    return ModelTagDefResponse(name=row.name, description=row.description)


@router.delete("/tags/{name}", status_code=204)
async def delete_model_tag(
    name: str,
    user: Annotated[User, Depends(require_owner)],
    session: AsyncSession = Depends(get_db_session),
    force: bool = False,
) -> None:
    """Delete a definition. Referenced + no force → 409 with the offending
    ``model_ids`` (confirm-and-force flow, spec D4). Absent name → 404.

    ``force`` is a query param (declared last so the dependency params keep
    Python's non-default-before-default ordering)."""
    try:
        deleted = await ModelTagStore(session).delete_tag_def(name, force=force)
    except ModelTagInUse as exc:
        raise HTTPException(
            status_code=409,
            detail={
                "error": "ModelTagInUse",
                "detail": str(exc),
                "model_ids": list(exc.model_ids),
            },
        ) from exc
    if not deleted:
        raise HTTPException(status_code=404, detail="model tag not found")
    await session.commit()


class AssignTagsRequest(BaseModel):
    tags: list[str] = Field(default_factory=list)


class AssignTagsResponse(BaseModel):
    model_id: str
    tags: list[str]


@router.put("/tags/assignments/{model_id}")
async def put_model_tag_assignments(
    model_id: str,
    body: AssignTagsRequest,
    user: Annotated[User, Depends(require_owner)],
    session: AsyncSession = Depends(get_db_session),
) -> AssignTagsResponse:
    """Full replacement of one model's tags (empty clears). Undefined tags →
    422; no saved config → 409 (the store refuses to auto-create the row)."""
    store = ModelTagStore(session)
    try:
        await store.assign_tags(model_id=model_id, tags=body.tags)
    except (ModelTagInvalidName, ModelTagUndefined) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except ModelTagConfigMissing as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    await session.commit()
    tags = sorted(await store.tags_for(model_id=model_id))
    return AssignTagsResponse(model_id=model_id, tags=tags)


# -- subscriptions (plans/subscription-providers.md, S1) ------------------------
#
# Per-user plan credentials (ChatGPT / Anthropic / ...): every user
# connects THEIR OWN plan — the credential lands in that user's pi-home
# auth.json (mode 0600), isolated by construction. Values never appear
# in any response; the read side only reports which credential names are
# set. Writes here, unlike the instance-wide inference row, are for the
# requesting user, so get_current_user (not require_owner).
#
# Mechanism: pi's documented credential-env (providers.md) — a stored
# credential's ``env`` object outranks the process environment for that
# provider. Uniform path for plan API keys and the unofficial
# ANTHROPIC_OAUTH_TOKEN route. Providers whose plans speak only OAuth
# sign-in (ChatGPT, Copilot, Google) report mode "sign-in": pasting is
# not possible, the S2 relay will drive ``pi login`` from this same
# panel. They are listed so the UI shows the honest full picture today.

SUBSCRIPTION_PROVIDERS: dict[str, dict[str, object]] = {
    "anthropic": {
        "label": "Anthropic",
        "mode": "api-key",
        "env": ("ANTHROPIC_API_KEY", "ANTHROPIC_OAUTH_TOKEN", "ANTHROPIC_AUTH_TOKEN"),
    },
    "openai": {
        "label": "ChatGPT plan — API models",
        "mode": "sign-in",
        "env": ("OPENAI_API_KEY",),
    },
    "openai-codex": {
        "label": "ChatGPT plan — Codex models",
        "mode": "sign-in",
        "env": (),
    },
    "github-copilot": {"label": "GitHub Copilot", "mode": "sign-in", "env": ()},
    "google-ai-ultra": {
        "label": "Google AI Ultra plan",
        "mode": "sign-in",
        "env": (),
    },
    "xai": {
        "label": "SuperGrok / X Premium",
        "mode": "sign-in",
        "env": ("XAI_API_KEY",),
    },
    "kimi-coding": {
        "label": "Kimi Code",
        "mode": "api-key",
        "env": ("KIMI_API_KEY",),
    },
    "meta": {"label": "Meta Muse", "mode": "sign-in", "env": ("META_API_KEY",)},
    "zai": {
        "label": "Z.AI GLM Coding Plan",
        "mode": "api-key",
        "env": ("ZAI_API_KEY",),
    },
    "zai-coding-cn": {
        "label": "Z.AI GLM Coding Plan (China)",
        "mode": "api-key",
        "env": ("ZAI_CODING_CN_API_KEY",),
    },
    "qwen-token-plan": {
        "label": "Qwen Token Plan (Team)",
        "mode": "api-key",
        "env": ("QWEN_TOKEN_PLAN_TEAM_API_KEY",),
    },
    "qwen-token-plan-cn": {
        "label": "Qwen Token Plan (Team, China)",
        "mode": "api-key",
        "env": ("QWEN_TOKEN_PLAN_TEAM_CN_API_KEY",),
    },
    "qwen-token-plan-individual": {
        "label": "Qwen Token Plan (Personal)",
        "mode": "api-key",
        "env": ("QWEN_TOKEN_PLAN_INDIVIDUAL_API_KEY",),
    },
    "qwen-token-plan-individual-cn": {
        "label": "Qwen Token Plan (Personal, China)",
        "mode": "api-key",
        "env": ("QWEN_TOKEN_PLAN_INDIVIDUAL_CN_API_KEY",),
    },
    "xiaomi-token-plan-ams": {
        "label": "Xiaomi MiMo Token Plan (Europe)",
        "mode": "api-key",
        "env": ("XIAOMI_TOKEN_PLAN_AMS_API_KEY",),
    },
    "xiaomi-token-plan-sgp": {
        "label": "Xiaomi MiMo Token Plan (Singapore)",
        "mode": "api-key",
        "env": ("XIAOMI_TOKEN_PLAN_SGP_API_KEY",),
    },
    "xiaomi-token-plan-cn": {
        "label": "Xiaomi MiMo Token Plan (China)",
        "mode": "api-key",
        "env": ("XIAOMI_TOKEN_PLAN_CN_API_KEY",),
    },
}


class SubscriptionCredentialRequest(BaseModel):
    provider: str
    api_key: str | None = None
    """Sugar for the provider's primary env name (empty string removes)."""
    env: dict[str, str] = Field(default_factory=dict)
    """Credential-env entries (e.g. ANTHROPIC_OAUTH_TOKEN). Names must be
    whitelisted for the provider; empty value removes the name."""


@router.get("/subscriptions")
async def get_subscriptions(
    request: Request,
    user: Annotated[User, Depends(get_current_user)],
) -> list[dict]:
    """Per-provider status for THIS user — provider, label, mode, and
    which whitelisted credential names are set. No values, ever."""
    renderer = getattr(request.app.state, "pi_renderer", None)
    if renderer is None:
        raise HTTPException(status_code=503, detail="pi runtime not enabled")
    auth = renderer.read_auth(user.id)
    out: list[dict] = []
    for provider, spec in SUBSCRIPTION_PROVIDERS.items():
        entry = auth.get(provider)
        env = entry.get("env") if isinstance(entry, dict) else None
        set_names = (
            [n for n in spec["env"] if isinstance(env, dict) and env.get(n)]
            if spec["env"]
            else []
        )
        # pi-owned oauth entries (S2) also count as connected.
        pi_connected = isinstance(entry, dict) and entry.get("type") not in (
            None,
            "api_key",
        )
        out.append(
            {
                "provider": provider,
                "label": spec["label"],
                "mode": spec["mode"],
                "env_names": list(spec["env"]),
                "credential_names": set_names,
                "connected": bool(set_names) or pi_connected,
            }
        )
    return out


@router.put("/subscriptions")
async def put_subscription(
    request: Request,
    body: SubscriptionCredentialRequest,
    user: Annotated[User, Depends(get_current_user)],
) -> dict:
    """Set/remove credential-env entries for one provider, in this
    user's own pi home."""
    renderer = getattr(request.app.state, "pi_renderer", None)
    if renderer is None:
        raise HTTPException(status_code=503, detail="pi runtime not enabled")
    spec = SUBSCRIPTION_PROVIDERS.get(body.provider)
    if spec is None:
        raise HTTPException(status_code=400, detail="unknown provider")
    allowed = set(spec["env"])
    if any(name not in allowed for name in body.env):
        raise HTTPException(
            status_code=422,
            detail=f"env names not accepted for {body.provider}: "
            + ", ".join(sorted(set(body.env) - allowed)),
        )
    updates: dict[str, str | None] = dict(body.env)
    if "api_key" in body.model_fields_set:
        primary = spec["env"][0] if spec["env"] else None
        if primary is None:
            raise HTTPException(
                status_code=422,
                detail=f"{body.provider} takes no pasteable key (sign-in only)",
            )
        updates[primary] = body.api_key
    try:
        renderer.update_auth_env(user.id, body.provider, updates)
    except ValueError as exc:  # renderer's traversal/shape guards
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"provider": body.provider, "saved": True}


# --- ChatGPT plan sign-in (device-code flow) --------------------------------
#
# The Codex models on a ChatGPT plan authenticate through OpenAI's device
# flow — no redirect URI back into *this* server, so it works headless:
# we fetch a user code, Gorim types it into auth.openai.com/codex/device in
# his own browser, and we poll until the grant lands. The token is written
# into the user's pi-home auth.json in the exact shape pi validates
# (pi-owned refreshes included — pi refreshes it on its own afterwards).
# Protocol mirrored from pi's own openai-codex login.

_CHATGPT_PROVIDER = "openai-codex"
_OPENAI_OAUTH_CLIENT_ID = os.environ.get(
    "OCTAVE_OPENAI_OAUTH_CLIENT_ID", "app_EMoamEEZ73f0CkXaXp7hrann"
)
_OPENAI_USERCODE_URL = "https://auth.openai.com/api/accounts/deviceauth/usercode"
_OPENAI_DEVICE_TOKEN_URL = "https://auth.openai.com/api/accounts/deviceauth/token"
_OPENAI_VERIFY_URI = "https://auth.openai.com/codex/device"
_OPENAI_TOKEN_URL = "https://auth.openai.com/oauth/token"
_OPENAI_DEVICE_REDIRECT = "https://auth.openai.com/deviceauth/callback"
_DEVICE_LOGIN_TTL = 900.0  # OpenAI's device-code lifetime

# user_id -> session; one live login per user, replaced on restart.
_device_logins: dict[str, dict[str, Any]] = {}


@router.post("/subscriptions/chatgpt/start")
async def chatgpt_signin_start(
    request: Request,
    user: Annotated[User, Depends(get_current_user)],
) -> dict:
    """Begin a ChatGPT-plan sign-in: returns the user code + URL to show."""
    renderer = getattr(request.app.state, "pi_renderer", None)
    if renderer is None:
        raise HTTPException(status_code=503, detail="pi runtime not enabled")
    async with httpx.AsyncClient(timeout=15.0) as client:
        res = await client.post(
            _OPENAI_USERCODE_URL,
            json={"client_id": _OPENAI_OAUTH_CLIENT_ID},
        )
    if res.status_code != 200:
        raise HTTPException(
            status_code=502,
            detail="OpenAI did not issue a sign-in code — try again shortly",
        )
    payload = res.json()
    device_auth_id = payload.get("device_auth_id")
    user_code = payload.get("user_code")
    if not device_auth_id or not user_code:
        raise HTTPException(status_code=502, detail="sign-in code response invalid")
    _device_logins[user.id] = {
        "device_auth_id": str(device_auth_id),
        "user_code": str(user_code),
        "expires_at": time.monotonic() + _DEVICE_LOGIN_TTL,
    }
    return {
        "user_code": str(user_code),
        "verification_uri": _OPENAI_VERIFY_URI,
        "expires_in": int(_DEVICE_LOGIN_TTL),
    }


@router.post("/subscriptions/chatgpt/poll")
async def chatgpt_signin_poll(
    request: Request,
    user: Annotated[User, Depends(get_current_user)],
) -> dict:
    """Poll the pending device grant. pending → keep polling; connected →
    the token is already written to the user's pi home."""
    renderer = getattr(request.app.state, "pi_renderer", None)
    if renderer is None:
        raise HTTPException(status_code=503, detail="pi runtime not enabled")
    session = _device_logins.get(user.id)
    if session is None:
        return {"status": "none"}
    if session["expires_at"] < time.monotonic():
        _device_logins.pop(user.id, None)
        return {"status": "expired"}
    async with httpx.AsyncClient(timeout=15.0) as client:
        res = await client.post(
            _OPENAI_DEVICE_TOKEN_URL,
            json={
                "device_auth_id": session["device_auth_id"],
                "user_code": session["user_code"],
            },
        )
        if res.status_code != 200:
            return {"status": "pending"}  # not approved yet (4xx) or slow down
        issued = res.json()
        auth_code = issued.get("authorization_code")
        code_verifier = issued.get("code_verifier")
        if not auth_code or not code_verifier:
            return {"status": "pending"}
        token = await client.post(
            _OPENAI_TOKEN_URL,
            data={
                "grant_type": "authorization_code",
                "client_id": _OPENAI_OAUTH_CLIENT_ID,
                "code": auth_code,
                "code_verifier": code_verifier,
                "redirect_uri": _OPENAI_DEVICE_REDIRECT,
            },
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
    if token.status_code != 200:
        _device_logins.pop(user.id, None)
        return {"status": "failed"}
    grants = token.json()
    access, refresh = grants.get("access_token"), grants.get("refresh_token")
    expires_in = grants.get("expires_in")
    if not access or not refresh or not isinstance(expires_in, (int, float)):
        _device_logins.pop(user.id, None)
        return {"status": "failed"}
    try:
        renderer.set_oauth_credential(
            user.id,
            _CHATGPT_PROVIDER,
            access=str(access),
            refresh=str(refresh),
            expires_ms=int(time.time() * 1000 + float(expires_in) * 1000),
        )
    except ValueError as exc:  # renderer shape guards
        raise HTTPException(
            status_code=500, detail="could not store the grant"
        ) from exc
    _device_logins.pop(user.id, None)
    return {"status": "connected"}
