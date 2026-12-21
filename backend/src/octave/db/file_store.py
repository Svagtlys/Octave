"""SessionFileStore: the page ledger (metadata rows + blobs on disk).

Never commits (store convention — routes own the transaction). Blob
bytes live outside SQLite under a root directory (``<user>/<id><ext>``);
rows are the index. Deleting a row deletes the blob best-effort — a
stranded blob is an orphan, a stranded row is a lie.
"""

from __future__ import annotations

import os
import re
import secrets
from pathlib import Path

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from octave.db.models.files import SessionFile

__all__ = ["SessionFileStore", "resolve_files_root", "sanitize_name"]

_EXT_BY_MIME = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/webp": ".webp",
    "image/gif": ".gif",
    "application/pdf": ".pdf",
}

_SAFE_CHARS = re.compile(r"[^A-Za-z0-9._ -]+")


def sanitize_name(name: str) -> str:
    """Display-only hygiene: strip path parts and control junk."""
    base = Path(name or "file").name
    cleaned = _SAFE_CHARS.sub("", base).strip(" .")
    return cleaned[:120] or "file"


def resolve_files_root(db_url: str) -> Path:
    """Files root: ``OCTAVE_FILES_ROOT`` wins; default is ``files/`` next
    to the SQLite database (so dev and the /data container both just
    work). Raises for non-sqlite URLs without the env override."""
    env = os.environ.get("OCTAVE_FILES_ROOT")
    if env:
        return Path(env)
    from sqlalchemy.engine import make_url

    try:
        database = make_url(db_url).database
    except Exception as exc:  # noqa: BLE001
        raise ValueError(f"unparseable DB URL for files root: {exc}") from exc
    if not database:
        raise ValueError(
            "cannot derive a files root; set OCTAVE_FILES_ROOT for this DB"
        )
    return Path(database).resolve().parent / "files"


class SessionFileStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    # -- blobs --------------------------------------------------------------

    def blob_path(self, row: SessionFile, files_root: Path) -> Path:
        # storage_key is server-generated and flat; guard anyway.
        return files_root / row.storage_key

    def read_blob(self, row: SessionFile, files_root: Path) -> bytes | None:
        path = self.blob_path(row, files_root)
        return path.read_bytes() if path.is_file() else None

    # -- CRUD ----------------------------------------------------------------

    async def add(
        self,
        *,
        session_id: str,
        user_id: str,
        data: bytes,
        filename: str,
        mime: str,
        source: str,
        files_root: Path,
    ) -> SessionFile:
        fid = secrets.token_hex(16)
        ext = _EXT_BY_MIME.get(mime, ".bin")
        key = f"{user_id}/{fid}{ext}"
        target = files_root / key
        target.parent.mkdir(parents=True, exist_ok=True)
        await _write_atomic(target, data)
        row = SessionFile(
            id=fid,
            session_id=session_id,
            user_id=user_id,
            filename=sanitize_name(filename),
            mime=mime,
            size_bytes=len(data),
            storage_key=key,
            source=source,
        )
        self._session.add(row)
        return row

    async def get(self, file_id: str) -> SessionFile | None:
        return await self._session.get(SessionFile, file_id)

    async def list_for_session(self, session_id: str) -> list[SessionFile]:
        res = await self._session.execute(
            select(SessionFile)
            .where(SessionFile.session_id == session_id)
            .order_by(SessionFile.created_at, SessionFile.id)
        )
        return list(res.scalars())

    async def delete_row(self, row: SessionFile, files_root: Path) -> None:
        await self._session.delete(row)
        try:
            path = self.blob_path(row, files_root)
            if path.is_file():
                path.unlink()
        except OSError:
            pass  # orphan blob beats crash; disk GC is a later problem

    async def delete_for_session(self, session_id: str) -> int:
        res = await self._session.execute(
            delete(SessionFile).where(SessionFile.session_id == session_id)
        )
        return int(res.rowcount or 0)


async def _write_atomic(path: Path, data: bytes) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)
