"""The ``inference_config`` singleton row + env bootstrap (Phase 5 relocation).

Lives in the db plane now: with the pi swap, Octave no longer *drives* an
inference adapter — this row is plain configuration the Settings UI edits
and two consumers read (the model-catalog projection into pi homes, and
session summaries' chat endpoint). The old ``octave/inference/`` adapter
stack is deleted; nothing builds connections from this row except plain
httpx call sites.
"""

from __future__ import annotations

from dataclasses import dataclass

from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.ext.asyncio import AsyncSession

from octave.db.models import InferenceConfig

__all__ = [
    "SINGLETON_ID",
    "InferenceConfigEntry",
    "InferenceConfigStore",
    "InferenceSettings",
]

SINGLETON_ID = "default"


@dataclass(frozen=True)
class InferenceConfigEntry:
    """The saved engine config. ``api_key`` is a secret: never log it."""

    adapter: str
    base_url: str
    api_key: str = ""
    default_model: str | None = None

    def __repr__(self) -> str:
        return (
            f"InferenceConfigEntry(adapter={self.adapter!r}, "
            f"base_url={self.base_url!r}, api_key='***', "
            f"default_model={self.default_model!r})"
        )


class InferenceSettings(BaseSettings):
    """Env-backed bootstrap config (``OCTAVE_INFERENCE_*`` vars / ``.env``).

    Display fallback only: GET settings shows these when no DB row exists
    (``source: "env"``). Runtime consumers prefer the DB row.
    """

    model_config = SettingsConfigDict(
        env_prefix="OCTAVE_INFERENCE_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    adapter: str = "openai"
    base_url: str = "http://localhost:11434/v1"
    api_key: str = ""
    default_model: str | None = None


def _to_entry(row: InferenceConfig) -> InferenceConfigEntry:
    return InferenceConfigEntry(
        adapter=row.adapter,
        base_url=row.base_url,
        api_key=row.api_key,
        default_model=row.default_model,
    )


class InferenceConfigStore:
    """CRUD over the singleton ``inference_config`` row. Never commits."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get(self) -> InferenceConfigEntry | None:
        row = await self._session.get(InferenceConfig, SINGLETON_ID)
        return None if row is None else _to_entry(row)

    async def upsert(
        self,
        *,
        adapter: str,
        base_url: str,
        default_model: str | None,
        api_key: str | None,
        clear_api_key: bool = False,
    ) -> InferenceConfigEntry:
        """Insert or update the singleton.

        Key semantics (spec §HTTP Surface): ``api_key=None`` keeps the stored
        key; **only** ``clear_api_key=True`` removes it — clear wins over any
        provided value.
        """
        row = await self._session.get(InferenceConfig, SINGLETON_ID)
        if row is None:
            row = InferenceConfig(
                id=SINGLETON_ID,
                adapter=adapter,
                base_url=base_url,
                default_model=default_model,
                api_key="" if (clear_api_key or api_key is None) else api_key,
            )
            self._session.add(row)
        else:
            row.adapter = adapter
            row.base_url = base_url
            row.default_model = default_model
            if clear_api_key:
                row.api_key = ""
            elif api_key is not None:
                row.api_key = api_key
        await self._session.flush()
        return _to_entry(row)
