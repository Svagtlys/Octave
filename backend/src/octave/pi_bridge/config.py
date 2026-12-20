"""pi runtime settings (``OCTAVE_PI_*`` env vars / ``.env``).

Mirrors ``octave.auth.config``: pydantic-settings bootstrap class. The
default is DISABLED — the in-house loop stays authoritative until the
parity gate passes; setting ``OCTAVE_PI_RUNTIME=1`` routes WS chat
commands to the pi runtime instead (swap plan P1-7).
"""

from pydantic_settings import BaseSettings, SettingsConfigDict

__all__ = ["PiRuntimeSettings"]


class PiRuntimeSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="OCTAVE_PI_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    runtime_enabled: bool = False
    """Master switch. True: WS prompt/steer/abort/set_model/ui_response
    commands go to supervised pi processes; False: legacy path."""

    bin: str = "pi"
    """pi executable (PATH-resolved or absolute)."""

    template_dir: str = ""
    """Deployer-owned pi config template (models.json/settings.json/...).
    Must exist when the runtime is enabled — startup fails loud."""

    home_root: str = ""
    """Root for per-user pi homes (rendered under it, mode 0700). Must be
    set when the runtime is enabled."""

    extensions_dir: str = ""
    npm_dir: str = ""
    """Shared deployer-owned npm package dir (manifest + lock + built
    node_modules for the extension pack). Symlinked into each home as
    npm/ so pi finds extension dependencies INSTANTLY — install-at-boot
    races model registration and kills the first fresh-home spawn."""

    ingest_enabled: bool = False

    mirror_dir: str = ""
    """ADR 0006 M1: rolling server-side copies of runner-hosted session
    transcripts (``<dir>/<session_id>.jsonl``), pushed after each settled
    turn — the fallback that lets a handoff proceed when the home PC is
    offline. Empty = mirroring off (handoff then requires a reachable
    old home)."""
    """Embed finished pi transcripts into the vault at spawn (P3-4)."""

    ingest_max_chunks: int = 80
    """Embed budget per spawn sweep (keeps spawn delay bounded)."""
    """Shared deployer-owned extension pack (e.g. runtime/extensions with
    octave-gate.ts). Symlinked into each home as extensions/ for pi's
    auto-discovery. Empty = no extension pack."""

    default_model: str = ""
    """Default model applied at every spawn: ``provider/model-id``
    (e.g. local-model/Qwen3.8-Flash-Next-Architect-GGUF-UD-Q3_K_XL).
    Empty = pi's own default resolution (fine for warm homes, a coin
    flip for fresh device homes — set it)."""

    idle_timeout_s: int = 900
    """Reap a session's pi process after this long without activity."""

    reap_interval_s: int = 30

    ready_timeout_s: float = 120.0
