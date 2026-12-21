"""``octave-auth`` — account maintenance from a shell.

``reset-password`` is break-glass credential recovery; ``create-user`` is
the owner-initiated registration path (public signup is closed by
policy); ``list`` shows the household. Prompt-less by design: passwords
arrive via ``--password-file`` or stdin, never argv (argv lands in shell
history and ``ps`` output). Runs a sync one-shot against the configured
DB — the only auth code path outside the app.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import secrets
import sys
from pathlib import Path

from sqlalchemy.ext.asyncio import async_sessionmaker

from octave.auth.passwords import Argon2Hasher
from octave.auth.store import AuthStore
from octave.db._bootstrap import create_sqlite_engine

__all__ = ["main"]


def _db_url_default() -> str:
    return os.environ.get("OCTAVE_DB_URL", "")


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="octave-auth",
        description="Octave account maintenance.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    reset = sub.add_parser(
        "reset-password",
        help="Set a user's password (password via --password-file or stdin).",
    )
    reset.add_argument(
        "--db-url", default=_db_url_default(), help="sqlite database URL/path"
    )
    reset.add_argument("username")
    reset.add_argument(
        "--password-file",
        type=Path,
        default=None,
        help="File containing the new password. Omit to read stdin.",
    )

    create = sub.add_parser(
        "create-user",
        help=(
            "Create an account (password via --password-file or stdin; "
            "omitting both generates one and prints it once)."
        ),
    )
    create.add_argument(
        "--db-url", default=_db_url_default(), help="sqlite database URL/path"
    )
    create.add_argument("username")
    create.add_argument("--display-name", default=None)
    create.add_argument(
        "--role",
        choices=("member", "admin"),
        default="member",
        help="admin grants household administration",
    )
    create.add_argument(
        "--password-file",
        type=Path,
        default=None,
        help="File containing the initial password. Omit to read stdin.",
    )

    listing = sub.add_parser("list", help="List accounts.")
    listing.add_argument(
        "--db-url", default=_db_url_default(), help="sqlite database URL/path"
    )
    return parser


def _read_password(args: argparse.Namespace) -> str | None:
    """--password-file > stdin (only when piped) > None (auto-generate)."""
    if getattr(args, "password_file", None) is not None:
        return args.password_file.read_text().strip()
    if not sys.stdin.isatty():
        return sys.stdin.read().strip()
    return None


async def _run_reset(args: argparse.Namespace) -> int:
    if args.password_file is not None:
        raw = args.password_file.read_text()
    else:
        raw = sys.stdin.read()
    password = raw.strip()
    if not password:
        print("error: empty password", file=sys.stderr)
        return 2

    engine = create_sqlite_engine(args.db_url)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with factory() as session:
            store = AuthStore(session)
            user = await store.get_by_username(args.username)
            if user is None:
                print(
                    f"error: no user {args.username!r}",
                    file=sys.stderr,
                )
                return 1
            await store.set_password_hash(user, Argon2Hasher().hash(password))
            await session.commit()
    finally:
        await engine.dispose()
    print(f"password reset for {user.username}")
    return 0


async def _run_create(args: argparse.Namespace) -> int:
    password = _read_password(args)
    generated = False
    if not password:
        password = secrets.token_urlsafe(12)
        generated = True
    engine = create_sqlite_engine(args.db_url)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with factory() as session:
            store = AuthStore(session)
            if await store.get_by_username(args.username) is not None:
                print(
                    f"error: user {args.username!r} already exists",
                    file=sys.stderr,
                )
                return 1
            await store.create_user(
                username=args.username,
                display_name=args.display_name or args.username,
                password_hash=Argon2Hasher().hash(password),
                role=args.role,
            )
            await session.commit()
    finally:
        await engine.dispose()
    print(f"created {args.username} (role={args.role})")
    if generated:
        print(
            "generated password (shown once, hand it over securely):\n"
            f"  {password}"
        )
    return 0


async def _run_list(args: argparse.Namespace) -> int:
    engine = create_sqlite_engine(args.db_url)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with factory() as session:
            users = await AuthStore(session).list_users()
    finally:
        await engine.dispose()
    for user in users:
        status = getattr(user.status, "value", user.status)
        role = getattr(user.role, "value", user.role)
        print(f"{user.username:24} {role:8} {status:12} {user.id}")
    return 0


def main(argv: list[str] | None = None) -> int:
    """argparse dispatch. Unknown user exits 1; misuse exits 2 (argparse)."""
    args = _build_parser().parse_args(argv)
    if not args.db_url:
        print("error: --db-url (or OCTAVE_DB_URL) is required", file=sys.stderr)
        return 2
    if args.command == "reset-password":
        return asyncio.run(_run_reset(args))
    if args.command == "create-user":
        return asyncio.run(_run_create(args))
    if args.command == "list":
        return asyncio.run(_run_list(args))
    raise AssertionError(f"unhandled command {args.command!r}")  # pragma: no cover


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
