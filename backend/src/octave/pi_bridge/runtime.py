"""Composition root for the pi runtime (swap P1-7).

Glues the parts into what the WS layer calls: supervisor + pihome
renderer + spawn plans + translation + hub fan-out. This is the ONLY
pi_bridge module that touches Octave's DB stores; everything below it
stays store-free, and the WS handler stays protocol-free (it forwards
command frames and knows nothing about pi).

Command surface (WS-facing, all gated by the caller's membership in the
existing handshake/join check):

- ``prompt(session_id, text)``        — user turn (fire-and-forget; deltas
  arrive via the broadcast sink, turn end is ``settled``)
- ``steer`` / ``follow_up``           — mid-run / after-run message queues
- ``abort``                           — kill the active run
- ``set_model(provider, model_id)``   — engine switch
- ``respond_ui(session_id, request_id, answer)`` — answer a pending
  extension dialog (method looked up from the recorded request — the
  client never gets to choose pi's per-method field shape)

Frames broadcast to joined sockets:

- ``{"type": "pi_event", "session_id": ..., "event": <envelope>}``  (the
  P1-6 translation output, verbatim)
- ``{"type": "pi_status", "session_id": ..., "state": ..., "crash_info": ...}``

``pi_session_id`` persistence on pi re-ID (fork/new_session) lands when
the UI exposes forking; sessions otherwise stay pinned to the Octave id
by ``--session-id`` pre-nomination, so there is nothing to persist yet.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
import sys
import time
import uuid
from collections.abc import Awaitable, Callable, Sequence
from pathlib import Path
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from octave.db.models import User
from octave.db.runner_store import RunnerStore
from octave.db.session_store import SessionStore
from octave.db.types import VaultKind
from octave.db.vault_store import VaultStore
from octave.mcp.config import StdioConfig
from octave.mcp.config_store import McpConfigStore, McpServerEntry, to_server_config
from octave.mcp.errors import McpConfigError

from .client import PiRpcClient, PiRpcError
from ..db.types import EventKind
from .collab import build_collab_prompt
from .persist import TranscriptWriter
from .config import PiRuntimeSettings
from .context_render import (
    DEFAULT_SYSTEM_PROMPT,
    LOCAL_MODELS_NAME,
    OCTAVE_CONTEXT_NAME,
    local_models_payload,
    octave_context_payload,
    skills_tree,
)
from .handoff import HandoffService, MirrorStore
from .mcp_render import MCP_JSON_NAME, mcp_json_for, safe_server_name
from .pihome import PihomeRenderer
from .runner_files import RunnerFiles
from .spawn_plan import build_spawn_plan
from .supervisor import PiSupervisor, SessionLiveness, SupervisedSession
from . import vision_bridge
from .datetime_ctx import format_stamp
from .translation import shape_ui_response, translate_event
from .transport import PiTransport, SubprocessTransport
from .ws_transport import WsTransport

log = logging.getLogger(__name__)

Broadcast = Callable[[str, dict[str, Any]], Awaitable[None]]

_LOCAL_HOST = "local"


def _octave_src_path() -> str:
    """PYTHONPATH value for recall children: this package's parent dir,
    plus whatever the server already had."""
    from pathlib import Path

    import octave as _octave

    src = str(Path(_octave.__file__).resolve().parent.parent)
    inherited = os.environ.get("PYTHONPATH", "")
    return src if not inherited else src + os.pathsep + inherited


def _parse_default_model(raw: str) -> tuple[str, str] | None:
    """`"provider/model-id"` -> ``("provider", "model-id")``; empty or
    malformed -> None (with the malformed case logged — silent is how
    coin-flip models happen)."""
    if not raw:
        return None
    provider, _, model_id = raw.partition("/")
    if not provider or not model_id:
        import logging

        logging.getLogger(__name__).warning(
            "OCTAVE_PI_DEFAULT_MODEL %r is not 'provider/model-id'; ignored", raw
        )
        return None
    return provider, model_id


def _json_bytes(payload: object) -> bytes:
    """Same bytes as ``PihomeRenderer.render_json`` (indent=1 + newline)."""
    import json

    return (json.dumps(payload, indent=1, ensure_ascii=False) + "\n").encode(
        "utf-8"
    )


class PiRuntime:
    """One per app. Owns the supervisor and the WS-facing command surface."""

    def __init__(
        self,
        *,
        settings: PiRuntimeSettings,
        session_factory: Any,  # async_sessionmaker[AsyncSession]
        renderer: PihomeRenderer,
        supervisor: PiSupervisor | None = None,
        adapter: Any = None,  # DbAdapter for VaultStore (list-only use here)
        device_registry: Any = None,  # pi_bridge.device_registry.DeviceRegistry
    ) -> None:
        self._settings = settings
        self._session_factory = session_factory
        self._renderer = renderer
        self._adapter = adapter
        self._device_registry = device_registry
        self._broadcast: Broadcast | None = None
        # ADR 0006 M1: handoff + rolling transcript mirrors.
        self._files = RunnerFiles(device_registry=device_registry)
        self._handoff = HandoffService(
            session_factory=session_factory,
            files=self._files,
            local_sessions_dir=self.home_sessions_dir,
            mirror=(
                MirrorStore(Path(settings.mirror_dir)) if settings.mirror_dir else None
            ),
        )
        self._mirror_busy: set[str] = set()
        # Durable transcript (the events table): user rows land from the
        # WS send path; stream rows accumulate per turn and commit on
        # settle. See pi_bridge/persist.py.
        self.transcript = TranscriptWriter(session_factory)
        # Automatic session titling (fire-and-forget, best-effort): a busy-set
        # guard per (session, stage) and the first-user seed the model-rename
        # stage folds in. Naming must never affect the conversation.
        self._naming_busy: set[str] = set()
        self._autoname_seed: dict[str, str] = {}
        self._turn_text: dict[str, list[str]] = {}
        self._turn_thinking: dict[str, list[str]] = {}
        # First thinking delta per session (monotonic) — settle turns it
        # into a "thought for N s" duration on the durable row.
        self._turn_thinking_start: dict[str, float] = {}
        # Did we see any streamed text/thinking this turn? Settle with an
        # EMPTY buffer after seeing stream data means our in-memory state
        # was lost (server restart mid-turn) — suspect a lost reply.
        self._turn_saw_stream: dict[str, bool] = {}
        self._lost_turn_suspect: set[str] = set()
        # (session_id, ui request id) -> pi dialog method, recorded when
        # the request streams past; the ONLY source for response shaping.
        self._pending_ui: dict[tuple[str, str], str] = {}
        # Headless turn waiters (C2 automations): session_id -> pending
        # futures, resolved on `settled`, rejected on process death.
        self._turn_waiters: dict[str, list[asyncio.Future[None]]] = {}
        self.supervisor = supervisor or PiSupervisor(
            transport_factory=self._transport_for,
            idle_timeout=settings.idle_timeout_s,
            reap_interval=settings.reap_interval_s,
            ready_timeout=settings.ready_timeout_s,
            on_state_change=self._on_state_change,
            on_event=self._on_event,
            default_model=_parse_default_model(settings.default_model),
            # No env default → the saved InferenceConfig decides. Without
            # this, a fresh container silently spawns pi on whatever the
            # provider lists first (a music model, in Lemonade's case).
            default_model_provider=self._db_default_model,
            # Per-agent model binding beats the global default (the
            # 'Octave agent tagged small loaded Qwen 3.8 Chat' bug).
            model_resolver=self.resolve_model_for_session,
        )

    # -- wiring ---------------------------------------------------------------

    def attach_broadcast(self, broadcast: Broadcast) -> None:
        self._broadcast = broadcast

    async def start(self) -> None:
        self.supervisor.start_reaper()

    async def shutdown(self) -> None:
        await self.transcript.flush()
        await self.transcript.close()
        await self.supervisor.shutdown()

    # -- command surface --------------------------------------------------------

    async def prompt(
        self, session_id: str, text: str, images: list[dict] | None = None
    ) -> str:
        """Send a user turn. A mid-run send is STEERED, never dropped.

        Pi rejects a plain ``prompt`` while the agent is streaming ("specify
        streamingBehavior"). Silently surfacing that rejection loses the
        user's message entirely — it renders in the composer's echo but
        never reaches the model — so we retry as a steering message, which
        pi delivers after the current turn's tool calls, before the next
        LLM call (rpc-commands.md#prompt).
        """
        text, images = await self._bridge_vision(session_id, text, images)
        stamped = await self._stamp_datetime(session_id, text)
        client = await self._live_client(session_id)
        try:
            return await client.prompt(stamped, images=images)
        except PiRpcError as exc:
            if "streaming" not in str(exc).lower():
                raise
            log.info("prompt rejected mid-run for %s; steering instead", session_id)
            return await client.prompt(
                stamped, images=images, streaming_behavior="steer"
            )

    async def _bridge_vision(
        self,
        session_id: str,
        text: str,
        images: list[dict] | None,
    ) -> tuple[str, list[dict] | None]:
        """Vision bridge: if the serving model lacks the ``vision`` tag and
        the message carries images, a small VL model describes them and the
        text model receives dense OCR-first descriptions instead of image
        blocks. Any uncertainty (no state, no tags, no base_url) falls back
        to TODAY's behavior — images pass through — rather than eating them."""
        if not images or not vision_bridge.bridge_enabled():
            return text, images
        try:
            client = await self._live_client(session_id)
            state = await client.request("get_state", timeout=10.0)
            model_id = str(((state or {}).get("model") or {}).get("id") or "")
        except Exception:  # noqa: BLE001
            return text, images
        if not model_id:
            return text, images
        from ..db.model_tags import ModelTagStore

        try:
            async with self._session_factory() as db:
                tags = await ModelTagStore(db).tags_for(model_id=model_id)
                base_url = await self._configured_base_url(db)
        except Exception:  # noqa: BLE001
            return text, images
        if "vision" in tags or not base_url:
            return text, images
        model = vision_bridge.vision_model_name()
        log.info("vision bridge: %s lacks vision; describing %d image(s) via %s",
                 model_id, len(images), model)
        try:
            await vision_bridge.ensure_loaded(base_url=base_url, model=model)
            descriptions = await vision_bridge.describe_images(
                images, base_url=base_url, model=model
            )
        except Exception as exc:  # noqa: BLE001
            log.warning("vision bridge failed for %s (%s); sending without images",
                        session_id, exc)
            note = (f"\n\n[{len(images)} image(s) were attached, but the "
                    "vision helper was unavailable — the descriptions are missing.]")
            return text + note, None
        return vision_bridge.splice_descriptions(text, descriptions), None

    async def _stamp_datetime(self, session_id: str, text: str) -> str:
        """F: prepend the ``[ctx: ...]`` date/time line when the session's
        agent opted in. Wire-only — durable rows are written with the clean
        text. Any lookup failure degrades to NO stamp (never fail a prompt
        over a clock)."""
        if not text.strip():
            return text
        try:
            async with self._session_factory() as db:
                from sqlalchemy import select

                from ..db.agent_store import DEFAULT_AGENT_ID, AgentDefinitionStore
                from ..db.models.core import User
                from ..db.models.sessions import Session

                row = (
                    await db.execute(
                        select(Session.agent_id, User.timezone)
                        .outerjoin(User, User.id == Session.created_by_user_id)
                        .where(Session.id == session_id)
                    )
                ).first()
                if row is None:
                    return text
                agent_id = row[0] or DEFAULT_AGENT_ID
                agent = await AgentDefinitionStore(db).get(agent_id)
                if not (agent.assignments or {}).get("inject_datetime"):
                    return text
                return format_stamp(row.timezone) + "\n" + text
        except Exception:  # noqa: BLE001
            log.warning("datetime stamp lookup failed for %s; sending clean", session_id)
            return text

    async def steer(self, session_id: str, text: str) -> None:
        client = await self._live_client(session_id)
        had_thinking = bool(self._turn_thinking.get(session_id))
        await client.request("steer", message=text)
        if had_thinking:
            # Steer boundary for the UI (piTranscript 'thinking_archive'):
            # thinking accumulated so far becomes a finished block; whatever
            # pi thinks next renders as a NEW block after the user's row.
            self._fanout(
                session_id,
                {"type": "pi_event", "event": {"t": "thinking_archive"}},
            )

    async def follow_up(self, session_id: str, text: str) -> None:
        client = await self._live_client(session_id)
        await client.request("follow_up", message=text)

    async def abort(self, session_id: str) -> None:
        client = await self._live_client(session_id)
        await client.request("abort", timeout=30.0)

    async def set_model(self, session_id: str, provider: str, model_id: str) -> None:
        client = await self._live_client(session_id)
        await client.request("set_model", provider=provider, modelId=model_id)

    async def respond_ui(
        self, session_id: str, request_id: str, answer: dict[str, Any]
    ) -> None:
        """Answer a pending extension dialog. The method comes from the
        RECORDED request, never from the client (single source for pi's
        per-method field shape; see translation.shape_ui_response)."""
        method = self._pending_ui.get((session_id, request_id))
        if method is None:
            raise PiRpcError(
                f"no pending dialog {request_id!r} for session {session_id!r}"
            )
        fields = shape_ui_response(method, answer)
        client = await self._live_client(session_id)
        await client.send_extension_ui_response(request_id, **fields)
        self._pending_ui.pop((session_id, request_id), None)

    def status(self, session_id: str) -> SupervisedSession | None:
        return self.supervisor.status(session_id)

    # -- cross-machine handoff (ADR 0006 M1) -----------------------------------

    async def handoff(self, session_id: str, to_host: str) -> dict[str, Any]:
        """Move the session's transcript + home to ``to_host`` ('local'
        or a runner name). Stops a live pi first (the file must not be
        appended to mid-copy); respawn stays lazy — the next prompt
        starts on the new home through the normal path."""
        status = self.supervisor.status(session_id)
        if status is not None and status.liveness in (
            SessionLiveness.SPAWNING,
            SessionLiveness.LIVE,
        ):
            await self.supervisor.stop(session_id)
        result = await self._handoff.run(session_id, to_host=to_host)
        self._fanout(session_id, {"type": "session_handoff", **result.as_dict()})
        return result.as_dict()

    def _schedule_autoname(self, session_id: str, stage: str, seed: str) -> None:
        """Queue a best-effort title for stage ``user`` or ``assistant``.
        Fire-and-forget like mirroring: a naming failure never touches the
        turn. One in-flight task per (session, stage)."""
        seed = (seed or "").strip()
        key = f"{session_id}:{stage}"
        if not seed or key in self._naming_busy:
            return
        if stage == "user":
            self._autoname_seed[session_id] = seed
        self._naming_busy.add(key)

        async def _run() -> None:
            try:
                await self._autoname(session_id, stage, seed)
            except Exception:  # noqa: BLE001 - cosmetic, like mirroring
                log.warning("auto-title failed for %s", session_id[:8], exc_info=True)
            finally:
                self._naming_busy.discard(key)

        try:
            asyncio.get_running_loop().create_task(_run())
        except RuntimeError:  # no loop on this thread — skip this stage
            self._naming_busy.discard(key)

    async def _autoname(self, session_id: str, stage: str, seed: str) -> None:
        from sqlalchemy import select

        from octave.db.models.base import utcnow
        from octave.db.models.sessions import Session
        from octave.services.naming import suggest_title

        async with self._session_factory() as db:
            cur = (
                await db.execute(
                    select(Session.title_source).where(Session.id == session_id)
                )
            ).first()
            if cur is None:
                return
            source = cur[0]
            # Never clobber a user's name. Stage gates encode the state
            # machine: None --(user msg)--> auto1 --(model msg)--> auto.
            if source == "user":
                return
            if stage == "user" and source is not None:
                return
            if stage == "assistant" and source != "auto1":
                return
            prompt = seed
            if stage == "assistant":
                first_user = self._autoname_seed.get(session_id, "")
                if first_user:
                    prompt = f"{first_user}\n[the assistant began: {seed}]"
            title = await suggest_title(prompt)
            if not title:
                return
            new_source = "auto1" if stage == "user" else "auto"
            await db.execute(
                Session.__table__.update()
                .where(Session.id == session_id)
                .values(title=title, title_source=new_source, updated_at=utcnow())
            )
            await db.commit()

        # Best-effort cosmetics: pi's own name, and a live rename to the UI
        # (unknown frame types are ignored by clients, so this is additive).
        client = self.supervisor.client(session_id)
        if client is not None:
            try:
                await client.request("set_session_name", name=title)
            except Exception:  # noqa: BLE001 - pi naming is cosmetic
                pass
        self._fanout(session_id, {"type": "session_renamed", "title": title})

    def _maybe_mirror(self, session_id: str) -> None:
        """Post-turn mirror push, fire-and-forget. Mirroring is
        best-effort by design: a failed copy must never touch the
        conversation."""
        if self._handoff.mirror is None or session_id in self._mirror_busy:
            return
        self._mirror_busy.add(session_id)

        async def _push() -> None:
            try:
                await self._mirror_push(session_id)
            except Exception:  # noqa: BLE001 - advisory, like ingest
                log.debug("mirror push failed for %s", session_id[:8], exc_info=True)
            finally:
                self._mirror_busy.discard(session_id)

        try:
            asyncio.get_running_loop().create_task(_push())
        except RuntimeError:  # no loop: transport thread edge — skip this turn
            self._mirror_busy.discard(session_id)

    async def _mirror_push(self, session_id: str) -> None:
        async with self._session_factory() as db:
            host, pi_sid = await SessionStore(db).get_pi_runtime(session_id)
            owner = await SessionStore(db).get_session_owner(session_id)
            if host == _LOCAL_HOST or owner is None:
                return  # local transcripts already live on this disk
            runner = await RunnerStore(db).get_by_name(host)
        if runner is None:
            return
        data = await self._files.export(
            runner, pi_sid or session_id, home=owner if runner.kind == "device" else ""
        )
        if data:
            self._handoff.mirror.save(session_id, data)

    # -- internals ----------------------------------------------------------------

    async def _live_client(self, session_id: str) -> PiRpcClient:
        """Spawn-on-demand client. A CRASHED session (PC slept, tunnel
        died, child segfaulted) revives transparently on the next command
        — the UI contract is "harness offline: send a message to resume,
        " rendered from the pi_status frame that already streamed. FAILED
        (bad config/runner) stays sticky and re-raises."""
        try:
            await self.supervisor.get_or_spawn(session_id)
        except PiRpcError:
            if (
                status := self.supervisor.status(session_id)
            ) is not None and status.liveness.value == "crashed":
                await self.supervisor.respawn(session_id)
            else:
                raise
        client = self.supervisor.client(session_id)
        if client is None:  # defensive: superseded by crash/stop mid-await
            sess = self.supervisor.status(session_id)
            raise PiRpcError(
                f"session {session_id!r} has no live pi process "
                f"(state {sess.liveness.value if sess else '?'})"
            )
        return client

    async def _transport_for(self, session_id: str) -> PiTransport:
        """Async factory: DB row + user home -> transport. Called per spawn."""
        async with self._session_factory() as db:
            store = SessionStore(db)
            host, pi_session_id = await store.get_pi_runtime(session_id)
            owner = await store.get_session_owner(session_id)
            profile = await store.get_collab_profile(session_id)
            agent_prompt = await store.get_spawn_agent_prompt(session_id)
            fleet_rows = await McpConfigStore(db).list_rows()
            runner = (
                None if host == _LOCAL_HOST else await RunnerStore(db).get_by_name(host)
            )
        if owner is None:
            raise PiRpcError(f"session {session_id!r} has no owner row")
        if host != _LOCAL_HOST:
            # Runner routing (ADR 0005): the PC owns the pi process;
            # one session per runner at a time (v1).
            if runner is None or not runner.enabled:
                raise PiRpcError(
                    f"runtime_host {host!r}: no enabled runner by that name "
                    "(register it under /api/runners)"
                )
            if runner.kind == "device":
                # Dial-in (pairing flow): the device runs its locally
                # installed pi with THESE args; its own pi-home bundle
                # (rendered by device_bundle below) provides config.
                from .device_registry import DialInTransport

                pid = pi_session_id or session_id
                return DialInTransport(
                    self._device_registry,
                    runner.id,
                    runner.name,
                    args=["--mode", "rpc", "--session-id", pid],
                    home=owner,
                    sid=pid,
                )
            return WsTransport(runner.endpoint, token=runner.bearer_token)
        paths = self._renderer.render(owner)
        # Fleet projection (P2-1): rows -> mcp.json, refreshed every spawn
        # so an edited server is live as soon as the harness restarts.
        payload = self._fleet_payload(fleet_rows, owner=owner)
        self._renderer.render_json(owner, MCP_JSON_NAME, payload)
        # Standing context + skills projection (P3): identity/preferences/
        # prompts ride a diffed system-prompt section via the octave-context
        # extension; vault skills become native SKILL.md dirs. home/skills
        # is machine-owned — the DB is the only editor.
        await self._project_context(owner)
        # Transcript ingest (P3-4): sweep finished conversations into the
        # vault BEFORE the model answers, so "what did we decide about X"
        # works in a brand-new session. Budgeted + advisory: broken
        # ingest must never block chat.
        await self._ingest_safe(owner, paths)
        # Collaboration profile ("ask me like I'm…"): rendered per spawn
        # so editing the profile lands on the next turn after a restart.
        # Only the local subprocess path (runner/device homes bake their
        # own config; extending it there is the follow-up).
        collab_text = build_collab_prompt(profile)
        # Per-chat agent (issue #187, finally real): the chosen agent's
        # prompt REPLACES the home SYSTEM.md for this session only —
        # per-session persona without racing shared-home renders between
        # concurrent chats of different agents.
        extra: list[str] = []
        if host == _LOCAL_HOST:
            if agent_prompt is not None:
                extra += ["--system-prompt", agent_prompt]
            if collab_text is not None:
                extra += ["--append-system-prompt", collab_text]
        plan = build_spawn_plan(
            pi_bin=self._settings.bin,
            pihome=paths,
            session_id=session_id,
            pi_session_id=pi_session_id,
            extra_args=tuple(extra),
        )
        # Observability (prompt-injection debugging): flags + presence of
        # the persona/append payloads — never the prompt text itself.
        log.info(
            "spawn %s: session=%s flags=%s system_prompt=%s append=%s",
            session_id,
            plan.pi_session_id,
            [a for a in plan.argv if a.startswith("--") and a != "--"],
            bool(agent_prompt) if host == _LOCAL_HOST else "runner",
            collab_text is not None if host == _LOCAL_HOST else "runner",
        )
        return SubprocessTransport(list(plan.argv), env=plan.env, cwd=str(plan.cwd))

    async def _ingest_safe(self, owner: str, paths: Any) -> None:
        if not self._settings.ingest_enabled or self._adapter is None:
            return
        try:
            from octave.ingest.worker import ingest_user_sessions
            from octave.recall.lemonade import embed, embedding_model_name

            stats = await ingest_user_sessions(
                session_factory=self._session_factory,
                adapter=self._adapter,
                sessions_dir=paths.sessions,
                user_id=owner,
                embed=embed,
                embedding_model=embedding_model_name(),
                dim=self._ingest_dim(),
                max_chunks=self._settings.ingest_max_chunks,
            )
            if stats.chunks or stats.error:
                log.info(
                    "ingest sweep user=%s: files=%d chunks=%d recent=%d err=%s",
                    owner[:8],
                    stats.files,
                    stats.chunks,
                    stats.skipped_recent,
                    stats.error,
                )
        except Exception:  # noqa: BLE001 — spawn must survive ingest
            log.exception("ingest sweep failed (advisory) for user %s", owner[:8])

    def _ingest_dim(self) -> int:
        config = getattr(self._adapter, "_DbAdapter__config", None) or getattr(
            self._adapter, "_config", None
        )
        dim = getattr(config, "embedding_dim", None)
        if not dim:
            from octave.db.config import DatabaseSettings

            dim = DatabaseSettings().to_db_config().embedding_dim
        return int(dim)

    def home_sessions_dir(self, user_id: str):  # -> Path
        """Sessions dir of one user's pi home (transcript source for
        summaries and ingest; paths() is pure path computation)."""
        return self._renderer.paths(user_id).sessions

    async def _projection_inputs(
        self,
        owner: str,
        *,
        device: bool = False,
        server_url: str = "",
        device_token: str = "",
    ) -> tuple[dict[str, Any], dict[str, str], dict[str, Any], str | None]:
        """All DB reads the pi-home projections need, in one session:
        (octave-context payload, skills tree, mcp.json payload, base_url,
        agent system prompt)."""
        async with self._session_factory() as db:
            from octave.db.agent_store import AgentDefinitionStore

            agent_row = await AgentDefinitionStore(db).get(DEFAULT_AGENT_ID)
            raw_prompt = (
                (agent_row.assignments or {}).get("prompt") if agent_row else None
            )
            user_row = await db.get(User, owner)
            vault = VaultStore(self._adapter, db)
            prefs = await vault.list_items(
                user_id=owner, kind=VaultKind.PREFERENCE, limit=500
            )
            prompts = await vault.list_items(
                user_id=owner, kind=VaultKind.PROMPT, limit=500
            )
            skills = await vault.list_items(
                user_id=owner, kind=VaultKind.SKILL, limit=500
            )
            fleet_rows = await McpConfigStore(db).list_rows()
            base_url = await self._configured_base_url(db)
        context = octave_context_payload(
            display_name=user_row.display_name if user_row else owner,
            handle=user_row.username if user_row else owner,
            preferences=prefs,
            prompts=prompts,
        )
        return (
            context,
            skills_tree(skills),
            self._fleet_payload(
                fleet_rows,
                owner=owner,
                device=device,
                server_url=server_url,
                device_token=device_token,
            ),
            base_url,
            (
                raw_prompt.strip()
                if isinstance(raw_prompt, str) and raw_prompt.strip()
                else None
            ),
        )

    async def _project_context(self, owner: str) -> None:
        """Vault rows -> octave-context.json + skills tree in the pi home."""
        context, skills, _mcp, base_url, agent_prompt = await self._projection_inputs(
            owner
        )
        self._renderer.render_json(owner, OCTAVE_CONTEXT_NAME, context)
        # Blank agent prompt = Octave's own home-assistant persona — a
        # coding-agent preamble in a personal-assistant product is the
        # wrong ghost. The Agents UI text always wins when set.
        system_prompt = agent_prompt or DEFAULT_SYSTEM_PROMPT
        self._renderer.render_file(owner, SYSTEM_PROMPT_NAME, system_prompt + "\n")
        self._renderer.render_tree(owner, skills, replace_dir="skills")
        # Settings → Inference steers pi's model discovery (P5): configured
        # base_url -> <home>/local-models.json. No row / no base_url:
        # leave whatever the template shipped (loud, not guessed).
        if base_url:
            self._renderer.render_json(
                owner, LOCAL_MODELS_NAME, local_models_payload(base_url)
            )
            # The pi-local-models extension ignores PI_CODING_AGENT_DIR:
            # it reads {cwd}/.pi/agent/local-models.json. Mirror the
            # payload there too (same bytes as the root copy), so every
            # runtime form — local home and device bundle — agrees.
            self._renderer.render_agent_file(
                owner, LOCAL_MODELS_NAME, _json_bytes(local_models_payload(base_url))
            )

    async def device_bundle(
        self, owner: str, *, server_url: str = "", device_token: str = ""
    ) -> dict[str, bytes]:
        """The pi-home bundle a dial-in device needs (pairing flow):
        ``{relative posix path: bytes}``, byte-identical to what a local
        spawn renders — but assembled **purely in memory**. No temp home,
        no filesystem round trip, and the live home is never touched.

        Excludes ``sessions/`` (transcripts live on the device). The
        device materializes this with plain file writes — no symlinks, so
        Windows needs no elevated privileges.
        """
        context, skills, mcp, base_url, agent_prompt = await self._projection_inputs(
            owner,
            device=bool(device_token),
            server_url=server_url,
            device_token=device_token,
        )
        files = self._renderer.template_bundle()
        system_prompt = agent_prompt or DEFAULT_SYSTEM_PROMPT
        files[SYSTEM_PROMPT_NAME] = (system_prompt + "\n").encode("utf-8")
        files[MCP_JSON_NAME] = _json_bytes(mcp)
        if device_token:
            files[RECALL_BRIDGE_NAME] = _recall_bridge_bytes()
        files[OCTAVE_CONTEXT_NAME] = _json_bytes(context)
        if base_url:
            payload = _json_bytes(local_models_payload(base_url))
            files[LOCAL_MODELS_NAME] = payload
            # The pi-local-models extension ignores PI_CODING_AGENT_DIR:
            # it reads {cwd}/.pi/agent/local-models.json, falling back to
            # $HOME/.pi/agent/local-models.json. The host daemon spawns
            # pi with cwd = the home, so the extension-visible copy goes
            # at that relative path. (The root copy stays for pi itself.)
            files[f".pi/agent/{LOCAL_MODELS_NAME}"] = payload
        for rel, text in skills.items():
            files[rel] = text.encode("utf-8")
        return files

    async def _configured_base_url(self, db: AsyncSession) -> str | None:
        """Inference base_url that should steer pi's model discovery:
        env override wins; then the saved row; None = template rules."""
        import os

        env_url = os.environ.get("OCTAVE_PI_LOCAL_MODELS_URL")
        if env_url:
            return env_url
        from octave.db.models.inference import InferenceConfig

        row = await db.get(InferenceConfig, "default")
        return row.base_url if row and row.base_url else None

    async def resolve_model_for_session(
        self, session_id: str
    ) -> tuple[str, str] | None:
        """The session agent's model binding -> (provider, model_id).

        Tag bindings AND-resolve over InferenceConfig.model_tags
        (db.binding semantics); explicit bindings carry their adapter.
        None = no agent/binding, or the binding resolves to nothing —
        an unusable binding falls back to the global default WITH a
        loud warning, because a chat page must stay alive even when
        the Appendix is misconfigured."""
        from sqlalchemy import select

        from octave.db.models import Session as SessionRow

        try:
            async with self._session_factory() as db:
                agent_id = (
                    await db.execute(
                        select(SessionRow.agent_id).where(SessionRow.id == session_id)
                    )
                ).scalar_one_or_none()
                if agent_id is None:
                    return None
                from octave.db.agent_store import AgentDefinitionStore, model_for_tags
                from octave.db.binding import BindingNotResolved, resolve_binding

                agent = await AgentDefinitionStore(db).get(agent_id)
                if agent is None or not agent.model_binding:
                    return None
                from octave.db.types import ModelBinding
                from pydantic import TypeAdapter

                binding = TypeAdapter(ModelBinding).validate_python(
                    agent.model_binding
                )
                try:
                    resolved = await resolve_binding(
                        binding,
                        tag_lookup=lambda tags: model_for_tags(db, tags),
                    )
                except BindingNotResolved:
                    log.warning(
                        "agent %r on session %s: model binding %s resolves to "
                        "nothing — using the global default",
                        agent.name, session_id, agent.model_binding,
                    )
                    return None
                return (resolved.adapter or "local-model", resolved.model)
        except Exception:  # noqa: BLE001 — resolution is best-effort by design
            log.warning(
                "model binding resolution failed for %s", session_id, exc_info=True
            )
            return None

    async def apply_agent_model(self, session_id: str) -> bool:
        """Hot-switch the model of a LIVE session to its agent's binding
        (agent picker changed mid-session). Never spawns: a sleeping
        page picks the binding up at its next spawn anyway. Returns
        whether a switch was applied."""
        model = await self.resolve_model_for_session(session_id)
        if model is None:
            return False
        client = self.supervisor.alive_client(session_id)
        if client is None:
            return False
        provider, model_id = model
        await client.request("set_model", provider=provider, modelId=model_id)
        log.info("agent binding switched %s to %s/%s", session_id, provider, model_id)
        return True

    async def _db_default_model(self) -> tuple[str, str] | None:
        """(provider, model_id) from the saved InferenceConfig: the model
        the UI stores is an id in the pi-local-models provider's namespace
        (everything the engine serves is registered under 'local-model')."""
        from octave.db.models.inference import InferenceConfig

        async with self._session_factory() as db:
            row = await db.get(InferenceConfig, "default")
        if row is None or not row.default_model:
            return None
        return ("local-model", row.default_model)

    async def list_models(self, owner: str) -> list[dict[str, Any]]:
        """The model catalog, answered by a THROWAWAY pi (Phase 5).

        Settings' model list should show what the runtime can actually
        run — pi knows (models.json, local-models discovery, OAuth
        providers), so we ask pi. Never against the user's live home:
        a second process racing a running session's home is a hazard.
        Renders a one-off home from the template plus the current
        ``local-models.json`` projection, asks once, deletes it.

        Raises ``ModelCatalogError`` (routes map to 502).
        """
        from .model_catalog import list_models_via_pi

        catalog_id = f"catalog-{uuid.uuid4().hex}"
        paths = self._renderer.render(catalog_id)
        try:
            async with self._session_factory() as db:
                base_url = await self._configured_base_url(db)
            if base_url:
                self._renderer.render_json(
                    catalog_id, LOCAL_MODELS_NAME, local_models_payload(base_url)
                )
                # The extension reads {cwd}/.pi/agent/ (catalog cwd = home
                # root) — mirror it here too, exactly like _project_context.
                self._renderer.render_agent_file(
                    catalog_id,
                    LOCAL_MODELS_NAME,
                    _json_bytes(local_models_payload(base_url)),
                )
            return await list_models_via_pi(
                self._settings.bin, paths.root, home_env=paths.env()
            )
        finally:
            shutil.rmtree(paths.root, ignore_errors=True)

    def _fleet_payload(
        self,
        rows: Sequence[Any],
        *,
        owner: str,
        device: bool = False,
        server_url: str = "",
        device_token: str = "",
    ) -> dict[str, Any]:
        """ORM rows -> McpServerEntry list, skipping (loudly) rows whose
        config columns are corrupt; then the pure mcp.json projection.

        The built-in ``octave-recall`` server rides every fleet unless a
        user row already claims that name (theirs wins — an intentional
        override must survive projection).
        """
        entries: list[McpServerEntry] = []
        for row in rows:
            try:
                config = to_server_config(row)
            except McpConfigError:
                log.exception(
                    "mcp row %s: corrupt config; skipped in projection", row.id
                )
                continue
            entries.append(
                McpServerEntry(
                    id=row.id, name=row.name, enabled=row.enabled, config=config
                )
            )
        claimed = {
            safe_server_name(e.name).replace("-", "_") for e in entries
        }
        if "octave_recall" not in claimed:
            entries.append(
                _builtin_recall_entry(
                    owner,
                    device=device,
                    server_url=server_url,
                    device_token=device_token,
                )
            )
        return mcp_json_for(entries)

    def _on_event(self, session_id: str, ev: dict[str, Any]) -> None:
        if ev.get("type") == "extension_ui_request" and ev.get("id"):
            self._pending_ui[(session_id, str(ev["id"]))] = str(ev.get("method", ""))
        envelope = translate_event(ev)
        if envelope is None:
            return
        self._persist_stream(session_id, envelope)
        if envelope.get("t") == "settled":
            # Dialogs cannot outlive a settled turn.
            for key in [k for k in self._pending_ui if k[0] == session_id]:
                self._pending_ui.pop(key, None)
            self._release_turn_waiters(session_id, error=None)
            # ADR 0006 M1: the transcript is flushed and the turn is over
            # — the safe moment to mirror a runner-hosted session.
            self._maybe_mirror(session_id)
        self._fanout(session_id, {"type": "pi_event", "event": envelope})

    def _persist_stream(self, session_id: str, envelope: dict[str, Any]) -> None:
        """Live envelope -> durable transcript rows (order = event order)."""
        tag = envelope.get("t")
        if tag == "delta":
            self._turn_text.setdefault(session_id, []).append(
                str(envelope.get("data", ""))
            )
            self._turn_saw_stream[session_id] = True
        elif tag == "thinking":
            self._turn_thinking.setdefault(session_id, []).append(
                str(envelope.get("data", ""))
            )
            self._turn_saw_stream[session_id] = True
            self._turn_thinking_start.setdefault(session_id, time.monotonic())
        elif tag == "tool_start":
            args = envelope.get("args")
            self.transcript.enqueue(
                session_id,
                EventKind.TOOL_CALL,
                {
                    "call_id": envelope.get("callId"),
                    "tool": envelope.get("name"),
                    "arguments": args if isinstance(args, str) else json.dumps(args),
                },
            )
        elif tag == "tool_end":
            self.transcript.enqueue(
                session_id,
                EventKind.TOOL_RESULT,
                {
                    "call_id": envelope.get("callId"),
                    "tool": envelope.get("name"),
                    "content": envelope.get("output"),
                    "is_error": bool(envelope.get("isError")),
                },
            )
        elif tag == "settled":
            saw_stream = self._turn_saw_stream.pop(session_id, False)
            text = "".join(self._turn_text.pop(session_id, []))
            thinking = "".join(self._turn_thinking.pop(session_id, []))
            start = self._turn_thinking_start.pop(session_id, None)
            if saw_stream and not text and not thinking:
                # Streamed a reply we never durably wrote — the server
                # restarted mid-turn and the buffers died with it. Flag for
                # recovery from pi's session file on the next user message.
                self._lost_turn_suspect.add(session_id)
            payload: dict[str, Any] = {"content": text, "thinking": thinking or None}
            if thinking and start is not None:
                secs = round(time.monotonic() - start)
                if secs >= 1:
                    payload["thinking_secs"] = secs
            if text or thinking:
                self.transcript.enqueue(
                    session_id,
                    EventKind.ASSISTANT_MESSAGE,
                    payload,
                )
            if text.strip():
                self._schedule_autoname(session_id, "assistant", text)

    async def _recover_lost_turn(self, session_id: str) -> None:
        """Recover an assistant reply lost to a server restart mid-turn.

        Our in-memory turn buffers died with the old process, so the settle
        flush wrote nothing. pi's session file is the source of truth and
        it lives on the runner — fetch it, take the newest assistant
        message, and append it if it post-dates (and differs from) the
        last durable assistant row."""
        from datetime import datetime

        from sqlalchemy import select

        from octave.db.models.sessions import Event

        async with self._session_factory() as db:
            host, pi_sid = await SessionStore(db).get_pi_runtime(session_id)
            owner = await SessionStore(db).get_session_owner(session_id)
            if host == _LOCAL_HOST or owner is None or not pi_sid:
                return  # local/unknown: no runner to pull from
            runner = await RunnerStore(db).get_by_name(host)
        if runner is None:
            return
        data = await self._files.export(
            runner, pi_sid, home=owner if runner.kind == "device" else ""
        )
        if not data:
            return

        # Newest assistant message in the file (blocks: text + thinking).
        newest_ts: datetime | None = None
        newest_text = ""
        newest_thinking = ""
        for line in reversed(data.decode("utf-8", "replace").splitlines()):
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            if rec.get("type") != "message":
                continue
            msg = rec.get("message") or {}
            if msg.get("role") != "assistant":
                continue
            content = msg.get("content")
            text_parts: list[str] = []
            think_parts: list[str] = []
            if isinstance(content, str):
                text_parts.append(content)
            elif isinstance(content, list):
                for block in content:
                    if not isinstance(block, dict):
                        continue
                    if block.get("type") == "text" and block.get("text"):
                        text_parts.append(str(block["text"]))
                    elif (
                        block.get("type") == "thinking"
                        and block.get("thinking")
                    ):
                        think_parts.append(str(block["thinking"]))
            newest_text = "\n".join(text_parts).strip()
            newest_thinking = "\n".join(think_parts)
            ts_raw = rec.get("timestamp") or msg.get("timestamp")
            if isinstance(ts_raw, str):
                try:
                    newest_ts = datetime.fromisoformat(
                        ts_raw.replace("Z", "+00:00")
                    )
                except ValueError:
                    newest_ts = None
            break  # newest assistant record found (or not)
        if not newest_text:
            return

        # Compare with the last durable assistant row: only append when the
        # file's reply is newer AND different (dedupes re-settles).
        async with self._session_factory() as db:
            last = (
                await db.execute(
                    select(Event.seq, Event.created_at, Event.payload)
                    .where(
                        Event.session_id == session_id,
                        Event.kind == "assistant_message",
                    )
                    .order_by(Event.seq.desc())
                    .limit(1)
                )
            ).first()
        if last is not None:
            _last_seq, last_ts, last_payload = last
            last_content = (
                str(last_payload.get("content") or "").strip()
                if isinstance(last_payload, dict)
                else ""
            )
            if newest_text == last_content:
                return
            if newest_ts is not None and last_ts is not None:
                if newest_ts <= last_ts:
                    return

        self.transcript.enqueue(
            session_id,
            EventKind.ASSISTANT_MESSAGE,
            {"content": newest_text, "thinking": newest_thinking or None},
        )
        log.info(
            "recovered lost assistant reply for %s (%d chars)",
            session_id[:8],
            len(newest_text),
        )

    async def record_user_message(
        self,
        session_id: str,
        user_id: str,
        text: str,
        attachments: list[dict] | None = None,
    ) -> None:
        """Durable user row at send time — including mid-run steers. A
        missing participant identity must not cost the message."""
        # Before the user row lands: if the previous turn's reply was lost
        # to a server restart, recover it from pi's session file first so
        # transcript order stays honest (reply, then new user line).
        if session_id in self._lost_turn_suspect:
            self._lost_turn_suspect.discard(session_id)
            try:
                await self._recover_lost_turn(session_id)
            except Exception:  # noqa: BLE001 - recovery is best-effort
                log.warning(
                    "lost-turn recovery failed for %s", session_id[:8], exc_info=True
                )
        author: str | None = None
        try:
            async with self._session_factory() as db:
                participant = await SessionStore(db).get_participant_for_user(user_id)
                author = participant.id if participant is not None else None
        except Exception:  # noqa: BLE001
            log.warning("user participant lookup failed for %s", user_id)
        payload: dict = {"content": text}
        if attachments:
            payload["attachments"] = attachments
        self.transcript.enqueue(
            session_id,
            EventKind.USER_MESSAGE,
            payload,
            author_participant_id=author,
        )
        self._schedule_autoname(session_id, "user", text)

    def _on_state_change(self, sess: SupervisedSession) -> None:
        if sess.liveness is not SessionLiveness.LIVE and sess.crash_info:
            # A dead process must never strand headless waiters (C2): they
            # would hang until their wall-budget instead of failing now.
            self._release_turn_waiters(
                sess.session_id, error=sess.crash_info or "pi process died"
            )
        self._fanout(
            sess.session_id,
            {
                "type": "pi_status",
                "state": sess.liveness.value,
                "crash_info": sess.crash_info or None,
            },
        )

    # -- turn waiters (C2: headless automation runs) -------------------------

    def wait_for_turn_end(self, session_id: str) -> asyncio.Future[None]:
        """Future resolved when this session's turn settles, or rejected if
        the supervised process dies mid-turn. Register BEFORE prompting —
        settled can arrive on the transport thread the instant prompt
        returns. Cancelling is the caller's job (see :meth:`cancel_turn_wait`);
        waiters are dropped on settle/release either way."""
        fut: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        self._turn_waiters.setdefault(session_id, []).append(fut)
        return fut

    def cancel_turn_wait(self, session_id: str, fut: asyncio.Future[None]) -> None:
        """Unregister an abandoned waiter (wall-budget timeout path)."""
        waiters = self._turn_waiters.get(session_id)
        if not waiters:
            return
        waiters[:] = [f for f in waiters if f is not fut]
        if not waiters:
            self._turn_waiters.pop(session_id, None)

    def _release_turn_waiters(self, session_id: str, *, error: str | None) -> None:
        for fut in self._turn_waiters.pop(session_id, []):
            if fut.done():
                continue
            if error is None:
                fut.set_result(None)
            else:
                fut.set_exception(PiRpcError(f"session {session_id!r}: {error}"))

    def _fanout(self, session_id: str, frame: dict[str, Any]) -> None:
        """Sink calls are synchronous (transport threads); broadcasting is
        not — schedule it. Dropped frames before attach are logged once:
        spawning only happens after attach in the lifespan."""
        if self._broadcast is None:
            log.warning("pi frame dropped (hub not attached): %s", frame)
            return
        payload = {"session_id": session_id, **frame}
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            log.warning("pi frame dropped (no loop): %s", payload)
            return
        loop.create_task(self._broadcast(session_id, payload))


RECALL_SERVER_NAME = "octave-recall"
SYSTEM_PROMPT_NAME = "SYSTEM.md"
"""pi reads ``<agent-dir>/SYSTEM.md`` and uses it INSTEAD of its built-in
system prompt (docs/configuration.md). Octave ALWAYS ships this file:
the Agents UI's prompt (default agent definition, ``assignments.prompt``)
when set, else ``DEFAULT_SYSTEM_PROMPT`` — the home-assistant persona.
Pi's coding-agent preamble never reaches the product. Identity/
preferences still ride the octave-context extension section, and skills
still load — those are Octave/pi layers, not pi's base prompt."""

DEFAULT_AGENT_ID = "octave-default"
"""Built-in agent definition the UI edits; its prompt applies to all
sessions (single-agent runtime, D3)."""
RECALL_BRIDGE_NAME = "octave-recall-bridge.js"


def _recall_bridge_bytes() -> bytes:
    """The JS stdio-MCP bridge shipped inside device bundles (see
    _builtin_recall_entry's device branch)."""
    from pathlib import Path

    asset = (
        Path(__file__).resolve().parent.parent
        / "recall"
        / "assets"
        / "octave-recall-bridge.js"
    )
    return asset.read_bytes()


def _builtin_recall_entry(
    owner: str,
    *,
    device: bool = False,
    server_url: str = "",
    device_token: str = "",
) -> McpServerEntry:
    """The recall MCP server, spawned from OUR interpreter.

    ``octave`` must be importable by sys.executable; a source checkout
    without an editable install needs PYTHONPATH, which flows through
    pi to its stdio children (spawn_plan inherits os.environ).

    For DEVICE bundles the Python interpreter is a server-side path that
    does not exist on the laptop — the entry becomes the JS bridge
    instead: a ~100-line stdio MCP server shipped inside the bundle that
    forwards the three tools to ``POST /api/devices/recall`` (device
    token auth). Memory lives on the server either way; the laptop only
    ever moves text.
    """
    if device:
        return McpServerEntry(
            id="__builtin__:octave-recall",
            name=RECALL_SERVER_NAME,
            enabled=True,
            # direct: declare the three tools to the MODEL (pi's default
            # codemode hides them behind script namespaces — small
            # models don't find them there) and make the first prompt
            # wait for the bridge to connect.
            exposure="direct",
            config=StdioConfig(
                command="node",
                # Token replaced by the pi-host daemon with the real
                # absolute home path after unzip (pi resolves bare
                # relative args somewhere we don't control — absolute
                # is the only portable truth).
                args=["__OCTAVE_HOME__/octave-recall-bridge.js"],
                env={
                    "OCTAVE_SERVER_URL": server_url,
                    "OCTAVE_DEVICE_TOKEN": device_token,
                },
            ),
        )
    return McpServerEntry(
        id="__builtin__:octave-recall",
        name=RECALL_SERVER_NAME,
        enabled=True,
        exposure="direct",
        config=StdioConfig(
            command=sys.executable,
            args=["-m", "octave.recall.server"],
            env={
                "OCTAVE_RECALL_USER_ID": owner,
                # Don't rely on the server process having exported
                # PYTHONPATH: pin the package root of the RUNNING octave
                # install so the child can import it regardless.
                "PYTHONPATH": _octave_src_path(),
            },
        ),
    )
