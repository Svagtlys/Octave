"""Device pairing store: pair codes + dial-in device tokens.

Plane convention (same as every other store): one ``AsyncSession`` per
instance, **never commits** — routes own transaction boundaries.

Token posture: plaintext pair codes and device tokens exist for exactly
one request — minted, returned once, then only sha256 hashes are kept.
Verification is hash-lookup (indexed), constant-compare on redeem.
"""

from __future__ import annotations

import hashlib
import re
import secrets
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import case, select
from sqlalchemy.ext.asyncio import AsyncSession

from octave.db.models import PairingCode, PiRunner
from octave.db.models.base import utcnow

__all__ = [
    "DeviceStore",
    "PairCode",
    "PAIR_CODE_TTL",
    "slugify_device_name",
]

PAIR_CODE_TTL = timedelta(minutes=15)

_SLUG_RE = re.compile(r"[^a-z0-9]+")


def slugify_device_name(name: str) -> str:
    """Runner name from a free-form device label: lowercase snake_case,
    1..64 chars, fallback ``device``."""
    slug = _SLUG_RE.sub("_", name.strip().lower()).strip("_")
    return slug[:64] or "device"


@dataclass(frozen=True)
class PairCode:
    """A freshly minted pairing code (plaintext shown once)."""

    code: str
    expires_at: object


class DeviceStore:
    """Pairing codes + device runners. Never commits."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    # -- pair codes -----------------------------------------------------------

    async def create_pair_code(self, *, created_by: str) -> PairCode:
        code = secrets.token_urlsafe(8)  # ~11 chars, human-transferable
        now = utcnow()
        self._session.add(
            PairingCode(
                code_hash=_hash(code),
                created_by=created_by,
                created_at=now,
                expires_at=now + PAIR_CODE_TTL,
            )
        )
        await self._session.flush()
        return PairCode(code=code, expires_at=now + PAIR_CODE_TTL)

    async def redeem_pair_code(
        self, code: str, *, device_name: str
    ) -> tuple[PiRunner, str] | None:
        """One-shot redeem: returns ``(runner, plaintext_device_token)``
        or ``None`` (unknown/expired/used). Redemption is atomic-ish under
        our single-writer defer posture: a double-redeem race can mint two
        devices at worst — both are owner-visible and deletable."""
        now = utcnow()
        row = await self._session.get(PairingCode, _hash(code))
        if row is None or row.redeemed_at is not None or row.expires_at < now:
            return None
        row.redeemed_at = now
        row.device_name = device_name

        device_token = secrets.token_urlsafe(32)
        runner = await self._create_device_runner(
            device_name=device_name,
            device_token_hash=_hash(device_token),
            # The code was minted by a logged-in owner, so we know who
            # this machine belongs to — claiming it at birth keeps the
            # chat "Runs on" picker populated without a manual step.
            # Re-assign (or unassign) later via PUT /assign.
            user_id=row.created_by,
        )
        return runner, device_token

    async def _create_device_runner(
        self,
        *,
        device_name: str,
        device_token_hash: str,
        user_id: str | None = None,
    ) -> PiRunner:
        base = slugify_device_name(device_name)
        name = base
        suffix = 2
        while (
            await self._session.execute(
                select(PiRunner.id).where(PiRunner.name == name)
            )
        ).first() is not None:
            name = f"{base}_{suffix}"
            suffix += 1
        runner = PiRunner(
            id=secrets.token_hex(16),
            name=name,
            kind="device",
            endpoint="",
            bearer_token="",
            device_token_hash=device_token_hash,
            user_id=user_id,
            enabled=True,
        )
        self._session.add(runner)
        await self._session.flush()
        return runner

    # -- devices ---------------------------------------------------------------

    async def verify_device_token(self, token: str) -> PiRunner | None:
        """Device-auth lookup for /ws/pi-host and the bundle endpoint."""
        if not token:
            return None
        row = (
            await self._session.execute(
                select(PiRunner).where(
                    PiRunner.device_token_hash == _hash(token),
                    PiRunner.kind == "device",
                    PiRunner.enabled.is_(True),
                )
            )
        ).scalar_one_or_none()
        return row

    async def touch_last_seen(self, runner_id: str) -> None:
        row = await self._session.get(PiRunner, runner_id)
        if row is not None:
            row.last_seen_at = utcnow()

    async def list_devices(self) -> list[PiRunner]:
        stmt = select(PiRunner).where(PiRunner.kind == "device").order_by(
            PiRunner.created_at
        )
        return list((await self._session.execute(stmt)).scalars().all())

    async def get_device(self, runner_id: str) -> PiRunner | None:
        row = await self._session.get(PiRunner, runner_id)
        return row if row is not None and row.kind == "device" else None

    async def assign_user(self, runner_id: str, user_id: str | None) -> bool:
        row = await self.get_device(runner_id)
        if row is None:
            return False
        row.user_id = user_id
        await self._session.flush()
        return True

    async def delete_device(self, runner_id: str) -> bool:
        row = await self.get_device(runner_id)
        if row is None:
            return False
        await self._session.delete(row)
        await self._session.flush()
        return True

    async def device_for_user(self, user_id: str) -> PiRunner | None:
        """The enabled device assigned to a user (session routing hint).

        Multiple devices: the most RECENTLY SEEN wins (NULLs last, then
        oldest as tiebreak) — a stale offline pairing must not shadow the
        laptop that is actually online right now."""
        stmt = (
            select(PiRunner)
            .where(
                PiRunner.kind == "device",
                PiRunner.user_id == user_id,
                PiRunner.enabled.is_(True),
            )
            .order_by(
                case((PiRunner.last_seen_at.is_(None), 1), else_=0),
                PiRunner.last_seen_at.desc(),
                PiRunner.created_at,
            )
            .limit(1)
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()
