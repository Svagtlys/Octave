"""Per-user pi-home rendering (ADR 0004 plan P1-4, P1-5 layout).

Each Octave user gets an isolated ``PI_CODING_AGENT_DIR`` rendered from a
deployment-owned *template directory*. The renderer owns the directory
layout and its hygiene; where the template comes from (files on disk in
v1; the settings UI rendering models.json lands in Phase 5) is not this
module's concern.

Layout (all under ``base_dir/<user_id>/``, mode 0700):

    models.json / local-models.json / settings.json  — from template
    auth.json                                        — secret, mode 0600
    npm/            -> symlink to shared cache (if configured)
    extensions/     -> symlink to shared extension pack (if configured)
    sessions/       — pi session JSONL (per-user; the D1-b SoT lives here)

Invariants:

- **Path safety:** user ids are opaque tokens; anything path-shaped
  (``..``, ``/``, empty) fails loud — crossing user homes is a bug, not
  a fallback.
- **Atomic, idempotent writes:** tmp-file + ``os.replace``; identical
  content leaves the target untouched (mtime preserved), so re-rendering
  on every spawn is cheap and never yanks a file out from under a
  running child.
- **Secrets are secrets:** listed secret files get 0600 at open (not
  chmod-after-write) and their contents are never logged.
- **No writes outside the user's home** except creating missing parents.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import re
import shutil
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

log = logging.getLogger(__name__)

_USER_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")

#: Template files that carry credentials.
DEFAULT_SECRET_FILES = frozenset({"auth.json"})
#: Directory names copied verbatim from the template.
DEFAULT_TEMPLATE_FILES = ("models.json", "local-models.json", "settings.json")

GATE_POLICY_NAME = "octave-gate.json"
"""Policy file the octave-gate extension reads from the agent dir; the
deployer ships it in template_dir (render() skips it when absent)."""


class PihomeError(RuntimeError):
    pass


@dataclass(frozen=True)
class PihomePaths:
    """Resolved locations of one user's pi home."""

    root: Path
    sessions: Path

    def env(self) -> dict[str, str]:
        """Environment overlay for spawning pi in this home.

        ``--session-dir`` still wins over the env var in pi's precedence
        (cli.md); we pass both so stray child usage stays inside the home.
        """
        return {
            "PI_CODING_AGENT_DIR": str(self.root),
            "PI_CODING_AGENT_SESSION_DIR": str(self.sessions),
        }


class PihomeRenderer:
    """Renders/refreshes per-user pi homes from a template directory."""

    def __init__(
        self,
        *,
        base_dir: Path,
        template_dir: Path,
        shared_npm_dir: Path | None = None,
        shared_extensions_dir: Path | None = None,
        template_files: tuple[str, ...] = DEFAULT_TEMPLATE_FILES,
        secret_files: frozenset[str] = DEFAULT_SECRET_FILES,
    ) -> None:
        if not template_dir.is_dir():
            raise PihomeError(f"template dir not found: {template_dir}")
        self._base = Path(base_dir)
        self._template = Path(template_dir)
        self._npm = Path(shared_npm_dir) if shared_npm_dir else None
        self._extensions = (
            Path(shared_extensions_dir) if shared_extensions_dir else None
        )
        self._files = tuple(template_files)
        self._secrets = frozenset(secret_files)

    def paths(self, user_id: str) -> PihomePaths:
        root = self._base / _safe_user_id(user_id)
        return PihomePaths(root=root, sessions=root / "sessions")

    def render(self, user_id: str) -> PihomePaths:
        """Materialize (or refresh) one user's home. Idempotent."""
        paths = self.paths(user_id)
        paths.root.mkdir(parents=True, exist_ok=True)
        os.chmod(paths.root, 0o700)
        paths.sessions.mkdir(exist_ok=True)
        os.chmod(paths.sessions, 0o700)

        for name in self._files:
            src = self._template / name
            if not src.is_file():
                continue  # template omits it: not our problem to fail
            self._write_atomic(
                paths.root / name,
                src.read_bytes(),
                secret=name in self._secrets,
            )
        # auth.json rides the template only via an explicit template entry
        # or a secret copied by the deployer into template_dir.
        template_auth = self._template / "auth.json"
        if template_auth.is_file():
            self._write_atomic(
                paths.root / "auth.json", template_auth.read_bytes(), secret=True
            )

        if self._npm is not None and self._npm.is_dir():
            self._ensure_symlink(paths.root / "npm", self._npm)
        if self._extensions is not None and self._extensions.is_dir():
            self._ensure_symlink(paths.root / "extensions", self._extensions)

        return paths

    def template_bundle(self) -> dict[str, bytes]:
        """``{relative posix path: bytes}`` for everything this renderer
        copies from disk: template files (incl. auth.json) and the shared
        extensions dir, followed through symlinks. Pairs with
        ``PiRuntime.device_bundle`` for dial-in devices (no symlinks on
        the target machine, so extensions ship as plain files)."""
        files: dict[str, bytes] = {}
        for name in list(self._files) + ["auth.json"]:
            src = self._template / name
            if src.is_file():
                files[name] = src.read_bytes()
        if self._extensions is not None and self._extensions.is_dir():
            for path in sorted(self._extensions.rglob("*")):
                if path.is_file():
                    rel = path.relative_to(self._extensions).as_posix()
                    files[f"extensions/{rel}"] = path.read_bytes()
        # Extension DEPENDENCIES (pi-local-models & co.): ship the
        # manifest + lock so devices run one deterministic `npm install`
        # instead of letting pi install-on-boot (which races model
        # registration and kills the first spawn). node_modules itself
        # is NOT bundled — the device's own npm builds it, and no
        # 200 MB zips cross the wire.
        for name in ("npm/package.json", "npm/package-lock.json"):
            src = self._base_template_for(name)
            if src is not None:
                files[name] = src
        return files

    def _base_template_for(self, rel: str) -> bytes | None:
        """Read a template-relative file if present (nested paths ok)."""
        src = self._template / rel
        return src.read_bytes() if src.is_file() else None

    def render_json(self, user_id: str, name: str, payload: object) -> None:
        """Render a per-user generated JSON file (settings/skills/context).

        Lets the DB-driven renderers (Phase 5) and the standing-context
        writer (Phase 3) share this module's atomicity + permissions.
        """
        paths = self.paths(user_id)
        if not paths.root.is_dir():
            raise PihomeError(f"home not rendered for user {user_id!r}")
        _safe_filename(name)
        data = (json.dumps(payload, indent=1, ensure_ascii=False) + "\n").encode(
            "utf-8"
        )
        self._write_atomic(paths.root / name, data, secret=name in self._secrets)

    def render_file(self, user_id: str, rel: str, text: str) -> None:
        """Write one generated text file (SYSTEM.md …) atomically."""
        paths = self.paths(user_id)
        if not paths.root.is_dir():
            raise PihomeError(f"home not rendered for user {user_id!r}")
        target = paths.root / _safe_rel(rel)
        target.parent.mkdir(parents=True, exist_ok=True)
        self._write_atomic(target, text.encode("utf-8"), secret=False)

    def render_agent_file(self, user_id: str, name: str, data: bytes) -> None:
        """Mirror a generated config to ``<home>/.pi/agent/<name>``.

        Some pi extensions (pi-local-models) read ``{cwd}/.pi/agent/``
        and ignore ``PI_CODING_AGENT_DIR``. ``_safe_rel`` rightly rejects
        dot-prefixed parts for arbitrary callers, so the prefix is fixed
        here and only the filename is validated (same rule as
        ``render_json``). One purpose-built door, not an open policy.
        """
        paths = self.paths(user_id)
        if not paths.root.is_dir():
            raise PihomeError(f"home not rendered for user {user_id!r}")
        _safe_filename(name)
        target = paths.root / ".pi" / "agent" / name
        target.parent.mkdir(parents=True, exist_ok=True)
        self._write_atomic(target, data, secret=False)

    # -- subscription credentials (plans/subscription-providers.md S1) ------
    #
    # auth.json is pi's own credential store. We touch it only through
    # the documented credential-env mechanism (providers.md: a stored
    # credential's ``env`` object outranks the process environment for
    # that provider), one uniform path for plan API keys AND the
    # unofficial ANTHROPIC_OAUTH_TOKEN route. OAuth sign-in (S2) lets
    # pi write its own entries — read/merge here must preserve them.

    _PROVIDER_RE = re.compile(r"[a-z0-9][a-z0-9._-]{0,63}")

    def read_auth(self, user_id: str) -> dict:
        """The user's auth.json as a dict; ``{}`` when absent or
        unreadable (never raise — status pages must not die on a
        hand-mangled file; a spawn will fail loudly instead)."""
        path = self.paths(user_id).root / "auth.json"
        if not path.is_file():
            return {}
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}
        return data if isinstance(data, dict) else {}

    def update_auth_env(
        self, user_id: str, provider: str, updates: dict[str, str | None]
    ) -> None:
        """Merge credential-env entries for one provider (None/"" =
        remove that name). Never touches sibling providers or pi's own
        oauth entries beyond reading them back. Renders the home first
        if it does not exist yet (user connects a key before first chat)."""
        if not self._PROVIDER_RE.fullmatch(provider):
            raise PihomeError(f"invalid provider name: {provider!r}")
        root = self.paths(user_id).root
        if not root.is_dir():
            self.render(user_id)
        auth = self.read_auth(user_id)
        entry = auth.get(provider)
        if not isinstance(entry, dict):  # unreadable shape: our entry wins,
            entry = {}  # documented to clobber only that provider
        env = entry.get("env") if isinstance(entry.get("env"), dict) else {}
        for name, value in updates.items():
            if value is None or value == "":
                env.pop(name, None)
            else:
                env[name] = value
        if env:
            entry["env"] = env
            entry.setdefault("type", "api_key")
        else:
            entry.pop("env", None)
        husk = (
            entry.get("type") == "api_key"
            and "env" not in entry
            and "key" not in entry
        )
        if entry and not husk:
            auth[provider] = entry
        else:
            auth.pop(provider, None)
        # auth.json ∈ DEFAULT_SECRET_FILES -> atomic write, mode 0600.
        self.render_json(user_id, "auth.json", auth)

    def set_oauth_credential(
        self,
        user_id: str,
        provider: str,
        *,
        access: str,
        refresh: str,
        expires_ms: int,
    ) -> None:
        """Store a completed OAuth grant for one provider in the exact
        shape pi validates (``{type:"oauth", access, refresh, expires}``,
        expires = epoch milliseconds). A prior credential-env block for
        the same provider is preserved (per-provider overrides survive
        sign-in). Renders the home if needed."""
        if not self._PROVIDER_RE.fullmatch(provider):
            raise PihomeError(f"invalid provider name: {provider!r}")
        if not (access and refresh) or expires_ms <= 0:
            raise PihomeError("incomplete oauth grant")
        root = self.paths(user_id).root
        if not root.is_dir():
            self.render(user_id)
        auth = self.read_auth(user_id)
        entry = auth.get(provider)
        prev_env = entry.get("env") if isinstance(entry, dict) else None
        auth[provider] = {
            "type": "oauth",
            "access": access,
            "refresh": refresh,
            "expires": int(expires_ms),
        }
        if isinstance(prev_env, dict) and prev_env:
            auth[provider]["env"] = prev_env
        self.render_json(user_id, "auth.json", auth)

    def remove_file(self, user_id: str, rel: str) -> None:
        """Delete a generated file if present (a cleared prompt must not
        leave a stale SYSTEM.md shadowing pi's default forever)."""
        paths = self.paths(user_id)
        target = paths.root / _safe_rel(rel)
        target.unlink(missing_ok=True)

    def render_tree(
        self, user_id: str, files: Mapping[str, str], *, replace_dir: str | None = None
    ) -> None:
        """Write a relative-path file tree (``skills/<slug>/SKILL.md`` …).

        ``replace_dir`` (e.g. ``"skills"``) is wiped first so a deleted DB
        skill stops existing on the next spawn — rendered dirs are
        machine-owned. All paths are traversal-guarded; every file lands
        under the home root and nowhere else.
        """
        paths = self.paths(user_id)
        if not paths.root.is_dir():
            raise PihomeError(f"home not rendered for user {user_id!r}")
        if replace_dir:
            victim = paths.root / _safe_rel(replace_dir)
            if victim.is_dir():
                shutil.rmtree(victim)
        for rel, text in files.items():
            target = paths.root / _safe_rel(rel)
            target.parent.mkdir(parents=True, exist_ok=True)
            self._write_atomic(target, text.encode("utf-8"), secret=False)

    # -- internals -----------------------------------------------------------

    def _write_atomic(self, target: Path, data: bytes, *, secret: bool) -> None:
        try:
            current = target.read_bytes()
        except FileNotFoundError:
            current = None
        if current == data:
            return  # idempotent: no touch, no churn
        fd, tmp_name = tempfile.mkstemp(
            dir=str(target.parent), prefix=f".{target.name}.", suffix=".tmp"
        )
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(data)
                os.fchmod(fh.fileno(), 0o600 if secret else 0o644)
            os.replace(tmp_name, target)
        except BaseException:
            with contextlib.suppress(OSError):
                os.unlink(tmp_name)
            raise

    def _ensure_symlink(self, link: Path, target: Path) -> None:
        if link.is_symlink():
            if Path(os.readlink(link)) == target:
                return
            link.unlink()
        elif link.exists():
            # Real directory where a managed link belongs (e.g. pi wrote
            # before the share was configured): move it aside, never delete.
            backup = link.with_name(link.name + ".pre-pihome")
            log.warning("moving %s aside to %s", link, backup)
            link.rename(backup)
        link.symlink_to(target)


def _safe_user_id(user_id: str) -> str:
    if not _USER_ID_RE.match(user_id or ""):
        raise PihomeError(f"unsafe user id: {user_id!r}")
    return user_id


def _safe_filename(name: str) -> None:
    if not name or "/" in name or name.startswith(".") or not name.endswith(".json"):
        raise PihomeError(f"unsafe render filename: {name!r}")


_SAFE_PART_RE = re.compile(r"^[A-Za-z0-9._-]+$")


def _safe_rel(rel: str) -> str:
    """Validate a relative render path: no absolute, no traversal, no
    dot-prefixed parts. Returns the normalized posix form."""
    parts = PurePosixPath(rel).parts
    if not parts or rel.startswith("/") or ".." in parts:
        raise PihomeError(f"unsafe render path: {rel!r}")
    for part in parts:
        if part.startswith(".") or not _SAFE_PART_RE.match(part):
            raise PihomeError(f"unsafe render path: {rel!r}")
    return str(PurePosixPath(*parts))
