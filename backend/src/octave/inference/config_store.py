"""Inference config persistence — the singleton ``inference_config`` row.

Plane-owned store (the McpConfigStore pattern, issue #57): one
``AsyncSession`` per instance, **never commits** — routes own transaction
boundaries. ``api_key`` is a secret: the entry's ``__repr__`` redacts it and
no route ever serializes it.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from octave.db.models import InferenceConfig
from octave.inference.config import AdapterConfig

__all__ = ["SINGLETON_ID", "InferenceConfigEntry", "InferenceConfigStore"]

SINGLETON_ID = "default"
"""Fixed PK — there is exactly one inference config."""


@dataclass(frozen=True)
class InferenceConfigEntry:
    """The saved inference config, ready to project into an AdapterConfig."""

    adapter: str
    base_url: str
    api_key: str
    default_model: str | None

    def __repr__(self) -> str:
        return (
            f"InferenceConfigEntry(adapter={self.adapter!r}, "
            f"base_url={self.base_url!r}, api_key='***', "
            f"default_model={self.default_model!r})"
        )

    def to_adapter_config(self) -> AdapterConfig:
        """The single projection point. ``timeout_seconds``/``max_retries``
        are env-only knobs and keep their ``AdapterConfig`` defaults."""
        return AdapterConfig(
            adapter=self.adapter,
            base_url=self.base_url,
            api_key=self.api_key,
            default_model=self.default_model,
        )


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
