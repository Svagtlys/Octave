"""OIDC SSO routes against a mocked authentik (real RSA signatures, respx
transport). Mirrors the routes-app assembly of test_sessions.py.

The token endpoint mock signs lazily so tests can plant the handshake's
nonce (captured from the state cookie) before the callback runs — the
route rejects any token whose nonce doesn't match the handshake.
"""

from __future__ import annotations

import json
import time
from urllib.parse import unquote

import httpx
import pytest
import respx
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from joserfc import jwt
from joserfc.jwk import RSAKey
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from octave.auth.config import AuthSettings
from octave.auth.deps import SESSION_COOKIE
from octave.auth.oidc import OidcSettings
from octave.auth.passwords import DummyHasher
from octave.db._bootstrap import create_sqlite_engine
from octave.db.models import Base, User, UserIdentity
from octave.db.models.base import utcnow  # noqa: F401  (kept for parity)
from octave.middleware import add_error_handlers
from octave.routes import oidc as oidc_module
from octave.routes.auth import router as auth_router
from octave.routes.oidc import PROVIDER, STATE_COOKIE
from octave.routes.oidc import router as oidc_router

ISSUER = "https://auth.test/application/o/octave/"
CLIENT_ID = "octave-test"
CLIENT_SECRET = "s3cret"
JWKS_URI = "https://auth.test/api/jwks/"
AUTH_ENDPOINT = "https://auth.test/application/o/authorize/"
TOKEN_ENDPOINT = "https://auth.test/application/o/token/"

_key = RSAKey.generate_key(2048)
_other_key = RSAKey.generate_key(2048)

# tests plant the live handshake nonce here before hitting /callback
_hand: dict[str, str] = {}


def _id_token(
    *,
    sub: str = "subj-1",
    email: str = "gorim@rhythmichome.xyz",
    name: str = "Gorim",
    preferred: str = "gorim",
    nonce: str | None = None,
    aud: str = CLIENT_ID,
    iss: str = ISSUER,
    exp_offset: int = 300,
    email_verified: bool | None = True,
    key: RSAKey | None = None,
) -> str:
    claims = {
        "sub": sub,
        "aud": aud,
        "iss": iss,
        "iat": int(time.time()),
        "exp": int(time.time()) + exp_offset,
        "nonce": nonce if nonce is not None else _hand.get("nonce", "N"),
        "email": email,
        "name": name,
        "preferred_username": preferred,
    }
    if email_verified is not None:
        claims["email_verified"] = email_verified
    return jwt.encode({"alg": "RS256"}, claims, key or _key)


async def _oidc_app(
    tmp_path, *, settings: OidcSettings | None = None
) -> tuple[FastAPI, async_sessionmaker[AsyncSession]]:
    tmp_path.mkdir(parents=True, exist_ok=True)
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 'oidc.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    app = FastAPI()
    app.state.db_session_factory = factory
    app.state.auth_hasher = DummyHasher()
    app.state.auth_settings = AuthSettings(cookie_secure=False)
    app.state.oidc_settings = settings or OidcSettings(
        issuer=ISSUER,
        client_id=CLIENT_ID,
        client_secret=CLIENT_SECRET,
        allowed_email_domains="rhythmichome.xyz",
    )
    add_error_handlers(app)
    app.include_router(auth_router, prefix="/api")
    app.include_router(oidc_router, prefix="/api")
    return app, factory


def _client(app: FastAPI) -> AsyncClient:
    return AsyncClient(
        transport=ASGITransport(app=app), base_url="https://octave.test"
    )


def _mock_metadata() -> None:
    respx.get(ISSUER.rstrip("/") + "/.well-known/openid-configuration").mock(
        return_value=httpx.Response(
            200,
            json={
                "authorization_endpoint": AUTH_ENDPOINT,
                "token_endpoint": TOKEN_ENDPOINT,
                "jwks_uri": JWKS_URI,
            },
        )
    )
    respx.get(JWKS_URI).mock(
        return_value=httpx.Response(200, json={"keys": [_key.as_dict()]})
    )


def _mock_token_endpoint(make_token=lambda: _id_token()) -> None:
    # side effect so the token reflects _hand (the live nonce) at call time
    respx.post(TOKEN_ENDPOINT).mock(
        side_effect=lambda request: httpx.Response(
            200,
            json={
                "access_token": "at",
                "token_type": "Bearer",
                "id_token": make_token(),
            },
        )
    )


async def _login_and_capture(c: AsyncClient) -> dict:
    """Hit /login, return the parsed handshake, plant its nonce."""
    r = await c.get("/api/auth/oidc/login", follow_redirects=False)
    hand = json.loads(unquote(r.cookies[STATE_COOKIE]))
    _hand["nonce"] = hand["nonce"]
    return hand


@pytest.fixture(autouse=True)
def clean_state():
    oidc_module._doc_cache.clear()
    oidc_module._jwks_cache.clear()
    _hand.clear()
    yield
    oidc_module._doc_cache.clear()
    oidc_module._jwks_cache.clear()
    _hand.clear()


@respx.mock
async def test_status_advertises_oidc_when_configured(tmp_path):
    app, _ = await _oidc_app(tmp_path)
    async with _client(app) as c:
        r = await c.post("/api/auth/status")
    assert r.json() == {"setup_required": True, "oidc_enabled": True}


@respx.mock
async def test_login_redirects_with_pkce_and_state_cookie(tmp_path):
    _mock_metadata()
    app, _ = await _oidc_app(tmp_path)
    async with _client(app) as c:
        r = await c.get("/api/auth/oidc/login", follow_redirects=False)
    assert r.status_code == 302
    loc = r.headers["location"]
    assert loc.startswith(AUTH_ENDPOINT)
    assert "code_challenge_method=S256" in loc
    assert "nonce=" in loc
    cookie = unquote(r.cookies[STATE_COOKIE])
    assert "state" in cookie and "verifier" in cookie


@respx.mock
async def test_full_login_jit_provisions_user_and_identity(tmp_path):
    _mock_metadata()
    _mock_token_endpoint()
    app, factory = await _oidc_app(tmp_path)
    async with _client(app) as c:
        hand = await _login_and_capture(c)
        cb = await c.get(
            f"/api/auth/oidc/callback?state={hand['state']}&code=the-code",
            follow_redirects=False,
        )
        assert cb.status_code == 302 and cb.headers["location"] == "/"
        assert cb.cookies[SESSION_COOKIE]
        me = await c.get("/api/auth/me")
    assert me.status_code == 200
    body = me.json()
    assert body["username"] == "gorim"
    assert body["role"] == "member"
    async with factory() as s:
        user = await s.get(User, body["id"])
        assert user.password_hash is None  # SSO-only shape
        ident = (
            await s.execute(
                select(UserIdentity).where(
                    UserIdentity.provider == PROVIDER,
                    UserIdentity.subject == "subj-1",
                )
            )
        ).scalar_one()
        assert ident is not None and ident.user_id == user.id
        assert ident.email == "gorim@rhythmichome.xyz"


@respx.mock
async def test_existing_identity_reuses_user_no_duplicate_jit(tmp_path):
    _mock_metadata()
    _mock_token_endpoint()
    app, factory = await _oidc_app(tmp_path)
    async with _client(app) as c:
        for _ in range(2):
            hand = await _login_and_capture(c)
            cb = await c.get(
                f"/api/auth/oidc/callback?state={hand['state']}&code=c",
                follow_redirects=False,
            )
            assert cb.status_code == 302
    async with factory() as s:
        users = (
            (await s.execute(select(User).where(User.username == "gorim")))
            .scalars()
            .all()
        )
        idents = (
            await s.execute(
                select(func.count()).select_from(UserIdentity)
            )
        ).scalar_one()
    assert len(users) == 1 and idents == 1


@respx.mock
async def test_admin_email_gets_owner_role(tmp_path):
    _mock_metadata()
    _mock_token_endpoint(
        lambda: _id_token(email="momo@rhythmichome.xyz", preferred="momo")
    )
    app, _ = await _oidc_app(
        tmp_path,
        settings=OidcSettings(
            issuer=ISSUER,
            client_id=CLIENT_ID,
            client_secret=CLIENT_SECRET,
            admin_emails="momo@rhythmichome.xyz",
        ),
    )
    async with _client(app) as c:
        hand = await _login_and_capture(c)
        cb = await c.get(
            f"/api/auth/oidc/callback?state={hand['state']}&code=x",
            follow_redirects=False,
        )
        assert cb.status_code == 302
        me = await c.get("/api/auth/me")
    assert me.json()["role"] == "owner"


@respx.mock
async def test_email_domain_policy_blocks_alien(tmp_path):
    _mock_metadata()
    _mock_token_endpoint(lambda: _id_token(email="eve@evil.example"))
    app, factory = await _oidc_app(tmp_path)
    async with _client(app) as c:
        hand = await _login_and_capture(c)
        cb = await c.get(
            f"/api/auth/oidc/callback?state={hand['state']}&code=x",
            follow_redirects=False,
        )
        assert cb.status_code == 302
        assert "oidc=notallowed" in cb.headers["location"]
    async with factory() as s:
        n = (await s.execute(select(func.count()).select_from(User))).scalar_one()
        assert n == 0


@respx.mock
async def test_jit_disabled_refuses_unknown(tmp_path):
    _mock_metadata()
    _mock_token_endpoint()
    app, _ = await _oidc_app(
        tmp_path,
        settings=OidcSettings(
            issuer=ISSUER,
            client_id=CLIENT_ID,
            client_secret=CLIENT_SECRET,
            jit_provisioning=False,
        ),
    )
    async with _client(app) as c:
        hand = await _login_and_capture(c)
        cb = await c.get(
            f"/api/auth/oidc/callback?state={hand['state']}&code=x",
            follow_redirects=False,
        )
    assert "oidc=noprovision" in cb.headers["location"]


@respx.mock
async def test_state_mismatch_is_400(tmp_path):
    _mock_metadata()
    _mock_token_endpoint()
    app, _ = await _oidc_app(tmp_path)
    async with _client(app) as c:
        await c.get("/api/auth/oidc/login", follow_redirects=False)
        cb = await c.get(
            "/api/auth/oidc/callback?state=WRONG&code=x",
            follow_redirects=False,
        )
    assert cb.status_code == 400


@respx.mock
async def test_forged_token_wrong_key_is_401(tmp_path):
    _mock_metadata()
    # JWKS advertises OUR key; the token is signed with another one.
    _mock_token_endpoint(lambda: _id_token(key=_other_key))
    app, _ = await _oidc_app(tmp_path)
    async with _client(app) as c:
        hand = await _login_and_capture(c)
        cb = await c.get(
            f"/api/auth/oidc/callback?state={hand['state']}&code=x",
            follow_redirects=False,
        )
    assert cb.status_code == 401


@respx.mock
async def test_audience_mismatch_is_401(tmp_path):
    _mock_metadata()
    _mock_token_endpoint(lambda: _id_token(aud="someone-else"))
    app, _ = await _oidc_app(tmp_path)
    async with _client(app) as c:
        hand = await _login_and_capture(c)
        cb = await c.get(
            f"/api/auth/oidc/callback?state={hand['state']}&code=x",
            follow_redirects=False,
        )
    assert cb.status_code == 401


@respx.mock
async def test_expired_token_is_401(tmp_path):
    _mock_metadata()
    _mock_token_endpoint(lambda: _id_token(exp_offset=-600))
    app, _ = await _oidc_app(tmp_path)
    async with _client(app) as c:
        hand = await _login_and_capture(c)
        cb = await c.get(
            f"/api/auth/oidc/callback?state={hand['state']}&code=x",
            follow_redirects=False,
        )
    assert cb.status_code == 401


@respx.mock
async def test_username_collision_gets_suffix(tmp_path):
    _mock_metadata()
    _mock_token_endpoint()
    app, factory = await _oidc_app(tmp_path)
    async with factory() as s:
        from octave.auth.store import AuthStore

        store = AuthStore(s)
        await store.create_user(
            username="gorim", display_name="Local Gorim", password_hash="x"
        )
        await s.commit()
    async with _client(app) as c:
        hand = await _login_and_capture(c)
        cb = await c.get(
            f"/api/auth/oidc/callback?state={hand['state']}&code=x",
            follow_redirects=False,
        )
        assert cb.status_code == 302
        me = await c.get("/api/auth/me")
    assert me.json()["username"] == "gorim.2"


@respx.mock
async def test_disabled_flag_gives_404(tmp_path):
    app, _ = await _oidc_app(
        tmp_path, settings=OidcSettings()  # issuer empty → disabled
    )
    async with _client(app) as c:
        r = await c.get("/api/auth/oidc/login", follow_redirects=False)
    assert r.status_code == 404
