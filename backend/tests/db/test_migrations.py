"""Migrations run programmatically against a temp SQLite file."""

import json
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import create_engine, inspect, text

from octave.db.errors import DbMigrationError
from octave.db.migrations import current, upgrade

EXPECTED_TABLES = {
    "users",
    "agents",
    "participants",
    "sessions",
    "session_participants",
    "events",
    "mcp_servers",
    "vault_items",
    "inference_config",
    "mcp_tool_tag_defs",
    "mcp_global_config",
    "model_tag_defs",
    "pi_runners",
    "ingest_cursors",
}


def test_upgrade_creates_all_tables(tmp_path: Path) -> None:
    url = f"sqlite:///{tmp_path / 'm.db'}"
    upgrade(url)
    engine = create_engine(url)
    try:
        assert EXPECTED_TABLES <= set(inspect(engine).get_table_names())
    finally:
        engine.dispose()


def test_upgrade_is_idempotent(tmp_path: Path) -> None:
    url = f"sqlite:///{tmp_path / 'm.db'}"
    upgrade(url)
    upgrade(url)  # second run must not raise
    engine = create_engine(url)
    try:
        assert EXPECTED_TABLES <= set(inspect(engine).get_table_names())
    finally:
        engine.dispose()


def test_current_reports_head(tmp_path: Path) -> None:
    url = f"sqlite:///{tmp_path / 'm.db'}"
    assert current(url) is None
    upgrade(url)
    assert current(url) is not None


def test_upgrade_bad_url_raises_db_migration_error() -> None:
    with pytest.raises(DbMigrationError):
        upgrade("sqlite:////nonexistent-dir-42/x.db")


def test_migrated_schema_matches_models(tmp_path: Path) -> None:
    """The migration chain and the ORM must describe one schema.

    Catches autogenerate silently dropping CHECKs or composite FKs.
    """
    from octave.db.models import Base

    migrated_url = f"sqlite:///{tmp_path / 'eq.db'}"
    upgrade(migrated_url)
    migrated_engine = create_engine(migrated_url)

    model_url = f"sqlite:///{tmp_path / 'model.db'}"
    model_engine = create_engine(model_url)
    Base.metadata.create_all(model_engine)

    try:
        migrated = inspect(migrated_engine)
        model = inspect(model_engine)
        # ``alembic_version`` exists only in the migrated DB — exclude it.
        migrated_tables = set(migrated.get_table_names()) - {"alembic_version"}
        model_tables = set(model.get_table_names())
        assert migrated_tables == model_tables, (
            f"table set differs: migration={sorted(migrated_tables)} "
            f"models={sorted(model_tables)}"
        )
        for table in sorted(model_tables):
            assert (
                _columns(migrated, table) == _columns(model, table)
            ), f"columns differ for {table}"
            assert (
                _checks(migrated, table) == _checks(model, table)
            ), f"CHECK constraints differ for {table}"
            assert (
                _fks(migrated, table) == _fks(model, table)
            ), f"foreign keys differ for {table}"
    finally:
        migrated_engine.dispose()
        model_engine.dispose()


def _columns(insp: Any, table: str) -> set[tuple[str, str]]:
    return {(c["name"], str(c["type"])) for c in insp.get_columns(table)}


def _checks(insp: Any, table: str) -> set[str]:
    return {c["name"] for c in insp.get_check_constraints(table)}


def _fks(insp: Any, table: str) -> set[tuple[str, ...]]:
    """SQLite does not persist FK constraint names, so ``name`` is normalised
    to ``""`` on both sides — the comparison then checks columns + target."""
    return {
        (fk["name"] or "", tuple(fk["constrained_columns"]), fk["referred_table"])
        for fk in insp.get_foreign_keys(table)
    }


def test_model_tag_migrates_to_tag_binding(tmp_path: Path) -> None:
    """Old ``model_tag`` values survive as tag-form ``model_binding``."""
    url = f"sqlite:///{tmp_path / 'mig.db'}"
    upgrade(url, revision="4bf075ee2ede")  # pre-rework schema
    engine = create_engine(url)
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO agents (id, name, model_tag, status, created_at) "
                "VALUES ('a_1', 'Octave', 'quick', 'active', '2026-01-01 00:00:00')"
            )
        )
    engine.dispose()
    upgrade(url)  # to head
    engine = create_engine(url)
    with engine.connect() as conn:
        row = conn.execute(
            text("SELECT model_binding FROM agents WHERE id = 'a_1'")
        ).one()
    engine.dispose()
    assert json.loads(row.model_binding) == {"kind": "tag", "tag": "quick"}


def _seed_pre_auth_db(url: str) -> None:
    """Seed users/sessions/vault rows on the pre-auth schema (c9d4e2f6a1b8).

    Two users share a display_name collision ("Alice") to exercise username
    dedup; the third slugifies weirdly ("O'Brien!!" -> "o-brien"). u_old is the
    oldest by created_at. u_ghost deliberately has NO participant row.
    """
    engine = create_engine(url)
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO users (id, display_name, created_at) VALUES "
                "('u_old', 'Alice', '2026-01-01 00:00:00'), "
                "('u_new', 'Alice', '2026-02-01 00:00:00'), "
                "('u_odd', 'O''Brien!!', '2026-03-01 00:00:00')"
            )
        )
        # Participant for u_old and u_new only — u_ghost lacks one.
        conn.execute(
            text(
                "INSERT INTO participants (id, user_id, agent_id, label) VALUES "
                "('p_old', 'u_old', NULL, 'Alice'), "
                "('p_new', 'u_new', NULL, 'Alice')"
            )
        )
        conn.execute(
            text(
                "INSERT INTO sessions (id, created_by_user_id, parent_session_id, "
                "status, title, created_at, updated_at, ended_at) VALUES "
                "('s_1', 'u_old', NULL, 'active', NULL, "
                "'2026-01-02 00:00:00', '2026-01-02 00:00:00', NULL)"
            )
        )
        conn.execute(
            text(
                "INSERT INTO vault_items (id, user_id, kind, name, content, "
                "metadata, embedding, embedding_model, embedding_dim, created_at, "
                "updated_at) VALUES ('v_1', 'u_new', 'preference', 'Terse', 'x', "
                "'{}', NULL, NULL, NULL, '2026-03-02 00:00:00', "
                "'2026-03-02 00:00:00')"
            )
        )
    engine.dispose()


def test_pre_auth_db_backfill(tmp_path: Path) -> None:
    """The spec's migration-safety test: upgrading a DB with existing users
    backfills usernames (deduped), roles (oldest = owner), active status, an
    unknowable password_hash, and missing participant rows — while every
    pre-existing row survives."""
    url = f"sqlite:///{tmp_path / 'preauth.db'}"
    upgrade(url, revision="c9d4e2f6a1b8")  # pre-auth head
    _seed_pre_auth_db(url)
    upgrade(url)  # to head (auth schema)

    engine = create_engine(url)
    try:
        with engine.connect() as conn:
            users = {
                row.id: row
                for row in conn.execute(
                    text("SELECT id, username, role, status, password_hash "
                         "FROM users")
                )
            }
            # All three users survive with backfilled columns.
            assert set(users) == {"u_old", "u_new", "u_odd"}
            # Oldest by created_at is the single owner; everyone else member.
            roles = {u.id: u.role for u in users.values()}
            assert roles == {"u_old": "owner", "u_new": "member", "u_odd": "member"}
            # Everyone active.
            assert {u.status for u in users.values()} == {"active"}
            # password_hash set to a random unknowable value: non-null, and
            # not a hash of anything guessable — just require non-empty text.
            assert all(u.password_hash for u in users.values())
            # Usernames: unique, slugified, collisions get .2 suffix.
            usernames = sorted(u.username for u in users.values())
            assert len(set(usernames)) == 3
            assert "alice" in usernames
            assert any(u.startswith("alice.") for u in usernames)
            assert "o-brien" in usernames
            # Missing participant row backfilled; existing ones untouched.
            parts = {
                row.user_id
                for row in conn.execute(
                    text("SELECT user_id FROM participants WHERE user_id IS NOT NULL")
                )
            }
            assert parts == {"u_old", "u_new", "u_odd"}
            # Pre-existing data survives.
            sess = conn.execute(
                text("SELECT COUNT(*) FROM sessions WHERE id = 's_1'")
            ).scalar_one()
            vault = conn.execute(
                text("SELECT COUNT(*) FROM vault_items WHERE id = 'v_1'")
            ).scalar_one()
            assert sess == 1 and vault == 1
    finally:
        engine.dispose()


def test_mcp_server_headers_column_migrates_forward(tmp_path: Path) -> None:
    """A row written at the previous head survives the headers migration."""
    url = f"sqlite:///{tmp_path / 'mig.db'}"
    upgrade(url, revision="d8e5f3a7c2b9")  # head before this work item
    engine = create_engine(url)
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO mcp_servers (id, name, transport, command, enabled, "
                "created_at, updated_at) VALUES "
                "('m_1', 'Legacy', 'stdio', 'old-cmd', 1, "
                "'2026-01-01 00:00:00', '2026-01-01 00:00:00')"
            )
        )
    engine.dispose()
    upgrade(url)  # to head (includes the headers column)
    engine = create_engine(url)
    with engine.connect() as conn:
        row = conn.execute(
            text("SELECT headers FROM mcp_servers WHERE id = 'm_1'")
        ).one()
    engine.dispose()
    assert row.headers is None


def test_tool_tagging_schema(tmp_path: Path) -> None:
    """Issue #22: tag-def registry table + per-server tool_tags column."""
    url = f"sqlite:///{tmp_path / 'm.db'}"
    upgrade(url)
    engine = create_engine(url)
    try:
        insp = inspect(engine)
        assert "mcp_tool_tag_defs" in insp.get_table_names()
        columns = {c["name"] for c in insp.get_columns("mcp_servers")}
        assert "tool_tags" in columns
    finally:
        engine.dispose()


def test_mcp_global_config_migration_creates_table(tmp_path: Path) -> None:
    """Issue #58: singleton mcp_global_config table with transport CHECK."""
    url = f"sqlite:///{tmp_path / 'm.db'}"
    upgrade(url)
    engine = create_engine(url)
    try:
        insp = inspect(engine)
        assert "mcp_global_config" in insp.get_table_names()
        columns = {c["name"] for c in insp.get_columns("mcp_global_config")}
        assert {
            "id",
            "transport",
            "request_timeout_seconds",
            "initialize_timeout_seconds",
            "restart_base_delay_seconds",
            "restart_max_delay_seconds",
            "restart_max_attempts",
        } <= columns
        checks = {c["name"] for c in insp.get_check_constraints("mcp_global_config")}
        assert "ck_mcp_global_config_transport" in checks
        # upgrade() inserts no rows — absence distinguishes "never configured"
        with engine.connect() as conn:
            count = conn.execute(
                text("SELECT COUNT(*) FROM mcp_global_config")
            ).scalar_one()
        assert count == 0
    finally:
        engine.dispose()
