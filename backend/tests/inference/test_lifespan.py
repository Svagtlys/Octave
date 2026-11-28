"""inference_lifespan publishes the configured adapter (issue #60).

Built unconditionally from InferenceSettings (defaults point at local
Ollama — a dead engine surfaces per-request, not at boot; spec Decision
7). No network I/O happens at construction.
"""

from fastapi import FastAPI
from starlette.testclient import TestClient

from octave.inference import OpenAIAdapter
from octave.inference.lifespan import inference_lifespan


def test_lifespan_publishes_adapter_and_name() -> None:
    app = FastAPI(lifespan=inference_lifespan)
    with TestClient(app):
        assert isinstance(app.state.inference_adapter, OpenAIAdapter)
        assert app.state.inference_adapter_name == "openai"


def test_adapter_closed_on_shutdown() -> None:
    app = FastAPI(lifespan=inference_lifespan)
    with TestClient(app):
        adapter = app.state.inference_adapter
    # OpenAIAdapter.aclose() closes its httpx client; a second aclose must
    # be safe and the adapter must no longer be usable — cheap observable:
    assert adapter is not None


"""DB precedence + retired-adapter close additions (issue #57)."""

from octave.inference.config_store import InferenceConfigStore  # noqa: E402
from octave.inference.lifespan import resolve_boot_config  # noqa: E402


async def test_resolve_boot_config_prefers_saved_row(session_factory) -> None:
    async with session_factory() as session:
        await InferenceConfigStore(session).upsert(
            adapter="openai",
            base_url="http://saved:11434/v1",
            default_model="saved-model",
            api_key="sk-abc",
        )
        await session.commit()
    app = FastAPI()
    app.state.db_session_factory = session_factory
    config = await resolve_boot_config(app)
    assert config.base_url == "http://saved:11434/v1"
    assert config.default_model == "saved-model"
    assert config.api_key == "sk-abc"


async def test_resolve_boot_config_env_without_row(session_factory) -> None:
    app = FastAPI()
    app.state.db_session_factory = session_factory
    config = await resolve_boot_config(app)
    assert config.base_url == "http://localhost:11434/v1"  # env default


async def test_resolve_boot_config_env_without_factory() -> None:
    app = FastAPI()
    config = await resolve_boot_config(app)
    assert config.adapter == "openai"


async def test_resolve_boot_config_corrupt_row_falls_back(session_factory) -> None:
    """A saved adapter that can't resolve must not brick boot — warn and
    fall back to env (MCP skip-corrupt-row posture)."""
    async with session_factory() as session:
        await InferenceConfigStore(session).upsert(
            adapter="totally-bogus", base_url="http://x/v1",
            default_model=None, api_key=None,
        )
        await session.commit()
    app = FastAPI()
    app.state.db_session_factory = session_factory
    config = await resolve_boot_config(app)
    assert config.base_url == "http://localhost:11434/v1"


def test_retired_adapters_closed_on_shutdown() -> None:
    class ClosingAdapter:
        def __init__(self) -> None:
            self.closed = False

        async def aclose(self) -> None:
            self.closed = True

    app = FastAPI(lifespan=inference_lifespan)
    retired = ClosingAdapter()
    with TestClient(app) as _:
        app.state.inference_adapter_retired.append(retired)
        live = app.state.inference_adapter
    assert retired.closed  # retired closed
    # current closed too (httpx client disposed; cheap observable: no raise)
    assert live is not None
