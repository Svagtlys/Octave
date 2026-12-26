"""Session-files routes: the page ledger (view what a page is made of).

Authz is the session gate (``resolve_access``) with the house verdict
mapping: missing -> 404, denied -> 403. Joined participants may read
(the conversation they joined showed the images); ledger writes are
gated the same way as today's page participation.

``GET /api/files/{file_id}`` serves bytes INLINE (images and PDFs open
in the browser); unknown/foreign ids 404.
"""

from __future__ import annotations

import json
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
from pydantic import BaseModel, Field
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


class LedgerItem(BaseModel):
    """One row in the page ledger: a file or an agent tool call. ``seq`` is
    the transcript entry to jump to for provenance (the tool call's own
    entry, or the message that introduced a file); null when unknown."""

    id: str
    kind: str  # "file" | "tool_call"
    seq: int | None = None
    created_at: str
    # file fields
    filename: str | None = None
    mime: str | None = None
    size_bytes: int | None = None
    source: str | None = None
    # tool_call fields
    label: str | None = None
    tool: str | None = None
    exposed_tool: str | None = None
    # tool_call detail (expandable row): input + joined output, truncated
    # with explicit flags (see _preview).
    arguments: str | None = None
    arguments_truncated: bool = False
    output: str | None = None
    output_truncated: bool = False
    is_error: bool = False
    # touched (agent write/edit) fields — path-only, no stored bytes
    path: str | None = None
    count: int = 1  # operations for this row (file: intros; touched: edit-chain length)
    deleted: bool = False  # touched row whose LAST op removed the path
    seqs: list[int] = Field(default_factory=list)  # all related transcript seqs (backlinks)


_WRITE_TOOLS = {
    "write",
    "edit",
    "patch",
    "apply_patch",
    "multiedit",
    "create_file",
    "write_file",
    "fs_write",
    "fs_edit",
}
"""Tool names (pi built-in or MCP, matched on the unprefixed name) whose
success creates or modifies a file on disk — the source of "touched" ledger
rows. Reads/bash/etc. are deliberately excluded."""

_DELETE_TOOLS = {"delete", "rm", "remove", "remove_file", "fs_delete", "trash"}


def _tool_name(ev: Any) -> str:
    """Unprefixed tool name for a tool_call event (built-in name, else the
    trailing segment of an ``mcp__server__tool`` exposed name)."""
    name = (ev.tool or "").lower()
    if not name and ev.exposed_tool:
        name = ev.exposed_tool.rsplit("__", 1)[-1].lower()
    return name


def _file_op(name: str) -> str | None:
    """Classify a tool name as a file write/edit or delete, else None."""
    if name in _WRITE_TOOLS:
        return "write"
    if name in _DELETE_TOOLS:
        return "delete"
    return None


def _extract_path(arguments: str | None) -> str | None:
    """Pull a filesystem path out of a write/edit tool call's JSON arguments."""
    if not arguments:
        return None
    try:
        args = json.loads(arguments)
    except (ValueError, TypeError):
        return None
    if not isinstance(args, dict):
        return None
    for key in ("path", "file_path", "filepath", "filename", "abs_path", "target", "file"):
        val = args.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return None


# Ledger detail previews: same honesty doctrine as the wire translation
# (pi_bridge/translation.py) — truncate with an explicit flag, never lose
# silently. Output is capped a bit looser than input (tool results are
# where the body lives).
_LEDGER_INPUT_CHARS = 4000
_LEDGER_OUTPUT_CHARS = 8000


def _preview(text: Any, limit: int) -> tuple[str | None, bool]:
    if not isinstance(text, str):
        return None, False
    if len(text) <= limit:
        return text, False
    return text[:limit], True


@router.get("/sessions/{session_id}/ledger", response_model=list[LedgerItem])
async def get_session_ledger(
    session_id: str,
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> Any:
    """The page ledger as a merged list: files (images/PDFs) + the agent's
    tool calls for this page. Each item carries a transcript ``seq`` so the
    UI can jump to where it was introduced / used (provenance). Additive over
    /files — files stay the source of truth for bytes; this is a view."""
    await _gate(session, session_id, user)
    store = SessionStore(session)
    files = await SessionFileStore(session).list_for_session(session_id)
    events = await store.list_ledger_events(session_id)
    # Expandable tool rows: input comes off the call row; output is joined
    # from its result (call_id match, last result wins on retry chains).
    results = await store.tool_results_by_call(session_id)

    # file provenance: every user_message seq that introduced a file id.
    file_seqs: dict[str, list[int]] = {}
    for ev in events:
        if ev.kind == "user_message" and ev.attachments:
            for att in ev.attachments:
                fid = att.get("id") if isinstance(att, dict) else None
                if fid:
                    file_seqs.setdefault(fid, []).append(ev.seq)

    items: list[dict[str, Any]] = []
    for f in files:
        seqs = file_seqs.get(f.id, [])
        items.append(
            {
                "id": f.id,
                "kind": "file",
                "seq": seqs[0] if seqs else None,
                "seqs": seqs,
                "count": len(seqs),
                "deleted": False,
                "created_at": f.created_at.isoformat(),
                "filename": f.filename,
                "mime": f.mime,
                "size_bytes": f.size_bytes,
                "source": f.source,
            }
        )
    for ev in events:
        if ev.kind == "tool_call":
            args_text, args_trunc = _preview(ev.arguments, _LEDGER_INPUT_CHARS)
            res = results.get(str(ev.call_id or ""), {}) if ev.call_id else {}
            out_text, out_trunc = _preview(res.get("content"), _LEDGER_OUTPUT_CHARS)
            items.append(
                {
                    "id": f"tc:{ev.seq}",
                    "kind": "tool_call",
                    "seq": ev.seq,
                    "created_at": ev.created_at.isoformat(),
                    "label": ev.exposed_tool or ev.tool or "tool",
                    "tool": ev.tool,
                    "exposed_tool": ev.exposed_tool,
                    "arguments": args_text,
                    "arguments_truncated": args_trunc,
                    "output": out_text,
                    "output_truncated": out_trunc,
                    "is_error": bool(res.get("is_error")),
                }
            )

    # "Created & touched": one row per path across its write/edit/delete
    # chain. count = operations, seqs = every change (backlinks), deleted =
    # the last op removed the path. Path-only — bytes are not snapshotted.
    touched: dict[str, dict[str, Any]] = {}
    for ev in events:
        if ev.kind != "tool_call":
            continue
        op = _file_op(_tool_name(ev))
        if not op:
            continue
        path = _extract_path(ev.arguments)
        if not path:
            continue
        rec = touched.setdefault(
            path,
            {
                "id": f"touch:{ev.seq}",
                "kind": "touched",
                "seq": ev.seq,
                "seqs": [],
                "count": 0,
                "deleted": False,
                "created_at": ev.created_at.isoformat(),
                "filename": path.rsplit("/", 1)[-1] or path,
                "source": "agent",
                "path": path,
                "label": ev.exposed_tool or ev.tool,
            },
        )
        rec["seqs"].append(ev.seq)
        rec["count"] += 1
        rec["seq"] = ev.seq  # primary jump = latest change
        rec["created_at"] = ev.created_at.isoformat()
        rec["deleted"] = op == "delete"
    items.extend(touched.values())

    items.sort(key=lambda it: it["seq"] if it["seq"] is not None else 10**12)
    return items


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
