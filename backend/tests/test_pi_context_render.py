"""Standing-context + skills projection tests (Phase 3 P3-1/P3-2)."""

from pathlib import Path
from types import SimpleNamespace

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import async_sessionmaker

from octave.db._bootstrap import create_sqlite_engine
from octave.db.models import Base, User
from octave.db.types import VaultKind
from octave.db.vault_store import VaultStore
from octave.pi_bridge.config import PiRuntimeSettings
from octave.pi_bridge.context_render import (
    OCTAVE_CONTEXT_NAME,
    octave_context_payload,
    skill_markdown,
    skill_slug,
    skills_tree,
)
from octave.pi_bridge.pihome import PihomeError, PihomeRenderer
from octave.pi_bridge.runtime import PiRuntime
from tests.test_pi_runtime import FakeSupervisor


class TestPureRenderers:
    def test_payload_shape_and_order_preserved(self):
        row = SimpleNamespace
        payload = octave_context_payload(
            display_name="Mo",
            handle="mo",
            preferences=[row(name="B", content="b"), row(name="A", content="a")],
            prompts=[],
        )
        assert payload["identity"] == {"displayName": "Mo", "handle": "mo"}
        # Order is caller-controlled for byte-stable renders.
        assert [p["name"] for p in payload["preferences"]] == ["B", "A"]

    def test_skill_markdown_frontmatter_and_description_fallback(self):
        md = skill_markdown("Coffee", "Step one.\nStep two.", {})
        assert md.startswith("---\nname: \"Coffee\"\ndescription: \"Step one.\"")
        assert md.rstrip().endswith("Step two.")
        md2 = skill_markdown("Coffee", "body", {"description": "Custom desc"})
        assert 'description: "Custom desc"' in md2

    def test_skill_markdown_escapes_quotes(self):
        md = skill_markdown('He said "hi"', "x", {})
        assert 'name: "He said \\"hi\\""' in md

    def test_slug_and_collision_suffix(self):
        assert skill_slug("Coffee Orders!!") == "coffee-orders"
        rows = [
            SimpleNamespace(name="Dup", content="1", meta={}),
            SimpleNamespace(name="dup", content="2", meta={}),
        ]
        tree = skills_tree(rows)
        assert sorted(tree) == ["skills/dup-2/SKILL.md", "skills/dup/SKILL.md"]


class TestRenderTree:
    def _renderer(self, tmp_path: Path) -> PihomeRenderer:
        template = tmp_path / "tpl"
        template.mkdir()
        (template / "settings.json").write_text("{}")
        return PihomeRenderer(
            base_dir=tmp_path / "homes",
            template_dir=template,
            template_files=("settings.json",),
        )

    def test_writes_tree_and_replaces_dir(self, tmp_path: Path):
        r = self._renderer(tmp_path)
        r.render("u1")
        home = r.paths("u1").root
        r.render_tree("u1", {"skills/a/SKILL.md": "A", "skills/b/SKILL.md": "B"})
        assert (home / "skills/a/SKILL.md").read_text() == "A"
        # DB is the source of truth: replace wipes removed skills.
        r.render_tree("u1", {"skills/a/SKILL.md": "A2"}, replace_dir="skills")
        assert (home / "skills/a/SKILL.md").read_text() == "A2"
        assert not (home / "skills/b").exists()

    def test_traversal_and_dotfiles_rejected(self, tmp_path: Path):
        r = self._renderer(tmp_path)
        r.render("u1")
        for bad in ("../evil.md", "/abs/x.md", "a/../../b.md", ".hidden/x.md"):
            with pytest.raises(PihomeError):
                r.render_tree("u1", {bad: "x"})


@pytest_asyncio.fixture
async def real_env(tmp_path: Path):
    """Real sqlite + real renderer; vault seeded via VaultStore."""
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 'ctx.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    from octave.db.config import DbConfig
    from octave.db.sqlite_adapter import SqliteVecAdapter

    adapter = SqliteVecAdapter(
        DbConfig(
            adapter="sqlite-vec",
            url=f"sqlite+aiosqlite:///{tmp_path / 'ctx.db'}",
            embedding_dim=384,
        )
    )
    async with engine.begin() as conn:
        await adapter.ensure_vector_store(conn)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    from octave.db.config import DbConfig
    from octave.db.sqlite_adapter import SqliteVecAdapter

    adapter = SqliteVecAdapter(
        DbConfig(
            adapter="sqlite-vec",
            url=f"sqlite+aiosqlite:///{tmp_path / 'ctx.db'}",
            embedding_dim=384,
        )
    )
    async with factory() as session:
        session.add(
            User(
                id="alice",
                username="alice",
                display_name="Alice Zhang",
                role="owner",
                password_hash="x",
            )
        )
        vault = VaultStore(adapter, session)
        await vault.upsert(
            item_id="v-pref",
            user_id="alice",
            kind=VaultKind.PREFERENCE,
            name="Coffee order",
            content="Oat flat white, extra hot.",
        )
        await vault.upsert(
            item_id="v-prompt",
            user_id="alice",
            kind=VaultKind.PROMPT,
            name="Reply style",
            content="Always answer in one short paragraph.",
        )
        await vault.upsert(
            item_id="v-skill",
            user_id="alice",
            kind=VaultKind.SKILL,
            name="Garage Notes",
            content="The drill is on the left shelf.",
            meta={"description": "Where things are in the garage"},
        )
        await session.commit()
    template = tmp_path / "tpl"
    template.mkdir()
    (template / "settings.json").write_text("{}")
    renderer = PihomeRenderer(
        base_dir=tmp_path / "homes",
        template_dir=template,
        template_files=("settings.json",),
    )
    yield factory, renderer, adapter
    await engine.dispose()


class TestRuntimeProjection:
    async def test_spawn_projects_context_and_skills(self, real_env) -> None:
        factory, renderer, adapter = real_env

        rt = PiRuntime(
            settings=PiRuntimeSettings(runtime_enabled=True, bin="pi"),
            session_factory=factory,
            renderer=renderer,
            supervisor=FakeSupervisor(),
            adapter=adapter,
        )
        # Direct unit on the projection method (transport path covered
        # elsewhere; avoids a full session row). Home first, as in prod.
        renderer.render("alice")
        await rt._project_context("alice")
        home = renderer.paths("alice").root
        import json

        doc = json.loads((home / OCTAVE_CONTEXT_NAME).read_text())
        assert doc["identity"]["displayName"] == "Alice Zhang"
        assert doc["preferences"][0]["name"] == "Coffee order"
        assert doc["prompts"][0]["content"] == "Always answer in one short paragraph."
        skill_md = home / "skills/garage-notes/SKILL.md"
        assert skill_md.exists()
        assert "Where things are in the garage" in skill_md.read_text()


class TestAgentSystemPrompt:
    """Agents UI prompt -> <home>/SYSTEM.md (full replacement of pi's
    built-in prompt; docs/configuration.md)."""

    async def _set_agent_prompt(self, factory, prompt: str | None) -> None:
        from octave.db.models import Agent

        async with factory() as session:
            row = await session.get(Agent, "octave-default")
            if row is None:
                session.add(
                    Agent(
                        id="octave-default",
                        name="Octave",
                        assignments={"prompt": prompt},
                    )
                )
            else:
                row.assignments = {**(row.assignments or {}), "prompt": prompt}
                from sqlalchemy.orm.attributes import flag_modified

                flag_modified(row, "assignments")
            await session.commit()

    def _runtime(self, real_env):
        factory, renderer, adapter = real_env
        return PiRuntime(
            settings=PiRuntimeSettings(runtime_enabled=True, bin="pi"),
            session_factory=factory,
            renderer=renderer,
            supervisor=FakeSupervisor(),
            adapter=adapter,
        )

    async def test_spawn_renders_system_md(self, real_env) -> None:
        factory, renderer, _ = real_env
        await self._set_agent_prompt(factory, "You are Sage. Meow only.")
        rt = self._runtime(real_env)
        renderer.render("alice")
        await rt._project_context("alice")
        sysmd = renderer.paths("alice").root / "SYSTEM.md"
        assert sysmd.exists()
        assert sysmd.read_text().startswith("You are Sage.")

    async def test_blank_prompt_falls_back_to_home_assistant(self, real_env) -> None:
        """Blank = Octave's home-assistant persona, never pi's coding
        preamble (the product's ghost, not pi's)."""
        factory, renderer, _ = real_env
        await self._set_agent_prompt(factory, "temporaries")
        rt = self._runtime(real_env)
        renderer.render("alice")
        await rt._project_context("alice")
        sysmd = renderer.paths("alice").root / "SYSTEM.md"
        assert "temporaries" in sysmd.read_text()
        await self._set_agent_prompt(factory, None)
        await rt._project_context("alice")
        body = sysmd.read_text()
        assert "temporaries" not in body
        assert "home assistant" in body.lower()
        assert "coding assistant" not in body.lower()

    async def test_no_agent_row_still_ships_persona(self, real_env) -> None:
        """Fresh installs: no agents table row at all -> persona anyway."""
        from octave.db.models import Agent

        factory, renderer, _ = real_env
        async with factory() as session:
            row = await session.get(Agent, "octave-default")
            if row is not None:
                await session.delete(row)
            await session.commit()
        rt = self._runtime(real_env)
        renderer.render("alice")
        await rt._project_context("alice")
        assert "home assistant" in (
            renderer.paths("alice").root / "SYSTEM.md"
        ).read_text().lower()

    async def test_device_bundle_carries_system_md(self, real_env) -> None:
        factory, renderer, _ = real_env
        await self._set_agent_prompt(factory, "Device persona here.")
        rt = self._runtime(real_env)
        files = await rt.device_bundle(
            "alice", server_url="http://x", device_token="tok"
        )
        assert b"Device persona here." in files["SYSTEM.md"]

    async def test_device_bundle_falls_back_to_persona(self, real_env) -> None:
        factory, renderer, _ = real_env
        await self._set_agent_prompt(factory, None)
        rt = self._runtime(real_env)
        files = await rt.device_bundle(
            "alice", server_url="http://x", device_token="tok"
        )
        assert b"home assistant" in files["SYSTEM.md"].lower()


class TestLocalModelsProjection:
    def test_payload_strips_v1(self):
        from octave.pi_bridge.context_render import local_models_payload

        assert local_models_payload("https://lemonade.internal/api/v1/") == {
            "retry": {"attempts": 30, "delayMs": 5000},
            "url": "https://lemonade.internal/api"
        }
        p = local_models_payload("http://box:1234")
        assert p["url"] == "http://box:1234"
        assert p["retry"]["attempts"] == 30

    async def test_spawn_renders_local_models_from_inference_row(
        self, real_env
    ) -> None:
        factory, renderer, adapter = real_env
        from octave.db.models.inference import InferenceConfig

        async with factory() as db:
            db.add(
                InferenceConfig(
                    id="default",
                    adapter="openai",
                    base_url="http://rig.local:13305/v1",
                    api_key="",
                )
            )
            await db.commit()

        from octave.pi_bridge.config import PiRuntimeSettings
        from octave.pi_bridge.runtime import PiRuntime
        from tests.test_pi_runtime import FakeSupervisor

        rt = PiRuntime(
            settings=PiRuntimeSettings(runtime_enabled=True, bin="pi"),
            session_factory=factory,
            renderer=renderer,
            supervisor=FakeSupervisor(),
            adapter=adapter,
        )
        renderer.render("alice")
        await rt._project_context("alice")
        import json

        doc = json.loads(
            (renderer.paths("alice").root / "local-models.json").read_text()
        )
        assert doc == {
            "url": "http://rig.local:13305",
            "retry": {"attempts": 30, "delayMs": 5000},
        }
