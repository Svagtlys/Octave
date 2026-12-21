"""Session-files routes: the page ledger (view what a page is made of).

Authz is the session gate (``resolve_access``) with the house verdict
mapping: missing -> 404, denied -> 403. Joined participants may read
(the conversation they joined showed the images); ledger writes are
gated the same way as today's page participation.

``GET /api/files/{file_id}`` serves bytes INLINE (images and PDFs open
in the browser); unknown/foreign ids 404.
"""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, Any

from fastapi import (
    APIRouter,
    Depends,
    Form,
    HTTPException,
    Request,
    Response,
    UploadFile,
)
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from octave.auth.deps import get_current_user
from octave.db.deps import get_db_session
from octave.db.file_store import SessionFileStore
from octave.db.models import SessionFile, User
from octave.db.models.files import MAX_FILE_BYTES, VIEWABLE_MIMES
from octave.db.session_store import SessionStore

router = APIRouter(tags=["files"])


def _files_root(request: Request) -> Path:
    """Lifespan wires this; tests may set app.state.files_root directly."""
    root = getattr(request.app.state, "files_root", None)
    if root is None:
        raise HTTPException(status_code=503, detail="files storage not configured")
    return Path(root)


class FileMeta(BaseModel):
    id: str
    session_id: str
    filename: str
    mime: str
    size_bytes: int
    source: str
    created_at: str


def _meta(row: SessionFile) -> dict[str, Any]:
    return {
        "id": row.id,
        "session_id": row.session_id,
        "filename": row.filename,
        "mime": row.mime,
        "size_bytes": row.size_bytes,
        "source": row.source,
        "created_at": row.created_at.isoformat(),
    }


async def _gate(session: AsyncSession, session_id: str, user: User) -> None:
    verdict = await SessionStore(session).resolve_access(session_id, user.id)
    if verdict != "granted":
        raise HTTPException(
            status_code=404 if verdict == "missing" else 403,
            detail="session not found" if verdict == "missing" else "not your session",
        )


@router.get("/sessions/{session_id}/files", response_model=list[FileMeta])
async def list_session_files(
    session_id: str,
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> Any:
    await _gate(session, session_id, user)
    rows = await SessionFileStore(session).list_for_session(session_id)
    return [_meta(r) for r in rows]


@router.post("/sessions/{session_id}/files", status_code=201, response_model=FileMeta)
async def upload_session_file(
    session_id: str,
    request: Request,
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    file: Annotated[UploadFile | None, Form()] = None,
) -> Any:
    """Explicit ledger upload (chat images are mirrored automatically)."""
    await _gate(session, session_id, user)
    if file is None:
        raise HTTPException(status_code=422, detail="multipart 'file' field required")
    mime = (file.content_type or "").lower()
    if mime not in VIEWABLE_MIMES:
        raise HTTPException(
            status_code=415,
            detail=f"unsupported type (allowed: {', '.join(VIEWABLE_MIMES)})",
        )
    data = await file.read()
    if not data:
        raise HTTPException(status_code=422, detail="empty file")
    if len(data) > MAX_FILE_BYTES:
        raise HTTPException(status_code=413, detail="file too large (12 MB cap)")
    store = SessionFileStore(session)
    row = await store.add(
        session_id=session_id,
        user_id=user.id,
        data=data,
        filename=file.filename or "file",
        mime=mime,
        source="upload",
        files_root=_files_root(request),
    )
    await session.commit()
    return _meta(row)


@router.get("/files/{file_id}")
async def get_file_bytes(
    file_id: str,
    request: Request,
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> Response:
    store = SessionFileStore(session)
    row = await store.get(file_id)
    if row is None:
        raise HTTPException(status_code=404, detail="file not found")
    await _gate(session, row.session_id, user)
    data = store.read_blob(row, _files_root(request))
    if data is None:
        raise HTTPException(status_code=404, detail="file contents missing on disk")
    return Response(
        content=data,
        media_type=row.mime,
        headers={
            "Content-Disposition": f'inline; filename="{row.filename}"',
            "Cache-Control": "private, max-age=3600",
        },
    )


@router.delete("/files/{file_id}", status_code=204)
async def delete_file(
    file_id: str,
    request: Request,
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> None:
    store = SessionFileStore(session)
    row = await store.get(file_id)
    if row is None:
        raise HTTPException(status_code=404, detail="file not found")
    await _gate(session, row.session_id, user)
    await store.delete_row(row, _files_root(request))
    await session.commit()
