"""OIDC SSO routes — authorization-code + PKCE against authentik et al.

Flow (RP-initiated):
  GET /api/auth/oidc/login    → discovery (cached), state+nonce+PKCE, 302
  GET /api/auth/oidc/callback → verify state, exchange code, verify the ID
                                 token (sig/iss/aud/exp/nonce), JIT-provision
                                 or match the identity row, set the session
                                 cookie, 302 to "/"

Failures never render a bespoke page: we redirect to /login?oidc=<reason>
and the sign-in screen words it.

Settings (env, see octave.auth.oidc.OidcSettings): OCTAVE_OIDC_ISSUER,
OCTAVE_OIDC_CLIENT_ID, OCTAVE_OIDC_CLIENT_SECRET, plus policy knobs.
Tests override via ``app.state.oidc_settings`` and a mocked httpx.
"""

from __future__ import annotations

import base64
import hashlib
import json
import secrets
import time
from typing import Any
from urllib.parse import quote, unquote, urlencode

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from joserfc.errors import JoseError
from joserfc.jwk import KeySet
from joserfc.jwt import decode as jwt_decode
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from octave.auth.deps import get_auth_service, get_db_session
from octave.auth.oidc import (
    OidcSettings,
    email_allowed,
    is_admin_email,
    normalize_email,
    username_candidate,
    with_collision_suffix,
)
from octave.auth.service import AuthService
from octave.auth.store import AuthStore
from octave.db.models import User
from octave.db.models.base import utcnow
from octave.db.types import UserRole
from octave.routes.auth import _set_session_cookie

router = APIRouter(prefix="/auth/oidc", tags=["auth"])

STATE_COOKIE = "octave_oidc_state"
PROVIDER = "authentik"
_DISCOVERY_TTL = 600.0
_HTTP_TIMEOUT = 15.0

# per-process caches: issuer → (expires_at, payload)
_doc_cache: dict[str, tuple[float, dict[str, Any]]] = {}
_jwks_cache: dict[str, tuple[float, KeySet]] = {}


def _settings(request: Request) -> OidcSettings:
    s = getattr(request.app.state, "oidc_settings", None)
    return s if isinstance(s, OidcSettings) else OidcSettings()


def _derive_redirect_uri(request: Request, settings: OidcSettings) -> str:
    if settings.redirect_uri:
        return settings.redirect_uri
    proto = request.headers.get("x-forwarded-proto", request.url.scheme)
    host = request.headers.get("x-forwarded-host") or request.headers.get("host")
    return f"{proto}://{host}/api/auth/oidc/callback"


async def _discovery(request: Request, issuer: str) -> dict[str, Any]:
    url = issuer.rstrip("/") + "/.well-known/openid-configuration"
    cached = _doc_cache.get(url)
    if cached and cached[0] > time.monotonic():
        return cached[1]
    async with httpx.AsyncClient(timeout=_HTTP_TIMEOUT) as client:
        res = await client.get(url)
    if res.status_code != 200:
        raise HTTPException(502, "SSO discovery failed — is the issuer URL right?")
    doc = res.json()
    _doc_cache[url] = (time.monotonic() + _DISCOVERY_TTL, doc)
    return doc


async def _key_set(request: Request, jwks_uri: str) -> KeySet:
    cached = _jwks_cache.get(jwks_uri)
    if cached and cached[0] > time.monotonic():
        return cached[1]
    async with httpx.AsyncClient(timeout=_HTTP_TIMEOUT) as client:
        res = await client.get(jwks_uri)
    if res.status_code != 200:
        raise HTTPException(502, "SSO key fetch failed")
    keys = KeySet.import_key_set(res.json())
    _jwks_cache[jwks_uri] = (time.monotonic() + _DISCOVERY_TTL, keys)
    return keys


def _verify_id_token(
    token: str, key_set: KeySet, *, client_id: str, issuer: str, nonce: str
) -> dict[str, Any]:
    """Signature + the claims that actually matter. Verification errors
    Signature verification errors (bad sig/alg/kid) become 401 — never a
    login."""
    try:
        obj = jwt_decode(token, key_set, algorithms=["RS256", "ES256", "ES384"])
    except JoseError as exc:
        raise HTTPException(401, "SSO token failed signature verification") from exc
    claims: dict[str, Any] = obj.claims
    now = time.time()
    if claims.get("exp") is not None and float(claims["exp"]) < now - 30:
        raise HTTPException(401, "SSO token expired — try again")
    if claims.get("nbf") is not None and float(claims["nbf"]) > now + 30:
        raise HTTPException(401, "SSO token not yet valid")
    aud = claims.get("aud")
    aud_list = aud if isinstance(aud, list) else [aud]
    if client_id not in [str(a) for a in aud_list]:
        raise HTTPException(401, "SSO token audience mismatch")
    if claims.get("iss") != issuer:
        raise HTTPException(401, "SSO token issuer mismatch")
    if claims.get("nonce") != nonce:
        raise HTTPException(401, "SSO nonce mismatch")
    return claims


def _fail(reason: str) -> RedirectResponse:
    return RedirectResponse(f"/login?oidc={reason}", status_code=302)


@router.get("/login")
async def oidc_login(request: Request) -> RedirectResponse:
    settings = _settings(request)
    if not settings.enabled:
        raise HTTPException(404, "SSO not configured")
    doc = await _discovery(request, settings.issuer)
    state = secrets.token_urlsafe(24)
    nonce = secrets.token_urlsafe(24)
    verifier = secrets.token_urlsafe(48)
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
        .rstrip(b"=")
        .decode()
    )
    params = urlencode(
        {
            "client_id": settings.client_id,
            "redirect_uri": _derive_redirect_uri(request, settings),
            "response_type": "code",
            "scope": settings.scopes,
            "state": state,
            "nonce": nonce,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
    )
    resp = RedirectResponse(
        f"{doc['authorization_endpoint']}?{params}", status_code=302
    )
    auth_settings = getattr(request.app.state, "auth_settings", None)
    resp.set_cookie(
        STATE_COOKIE,
        quote(json.dumps({"state": state, "nonce": nonce, "verifier": verifier})),
        httponly=True,
        secure=bool(getattr(auth_settings, "cookie_secure", False)),
        samesite="lax",
        path="/api/auth/oidc",
        max_age=600,
    )
    return resp


@router.get("/callback")
async def oidc_callback(  # noqa: C901 — linear flow, all branches return
    request: Request,
    state: str = "",
    code: str = "",
    error: str | None = None,
    session: AsyncSession = Depends(get_db_session),
    service: AuthService = Depends(get_auth_service),
) -> RedirectResponse:
    settings = _settings(request)
    if not settings.enabled:
        raise HTTPException(404, "SSO not configured")
    if error:  # user denied consent or the IdP errored
        return _fail("denied")
    raw = request.cookies.get(STATE_COOKIE)
    if not raw or not state:
        raise HTTPException(400, "SSO handshake expired — sign in again")
    try:
        hand = json.loads(unquote(raw))
    except ValueError:
        raise HTTPException(400, "SSO handshake state unreadable") from None
    if not secrets.compare_digest(str(hand.get("state", "")), state):
        raise HTTPException(400, "SSO state mismatch")

    doc = await _discovery(request, settings.issuer)
    async with httpx.AsyncClient(timeout=_HTTP_TIMEOUT) as client:
        res = await client.post(
            doc["token_endpoint"],
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": _derive_redirect_uri(request, settings),
                "client_id": settings.client_id,
                "client_secret": settings.client_secret,
                "code_verifier": str(hand.get("verifier", "")),
            },
        )
    if res.status_code != 200:
        return _fail("failed")
    id_token = res.json().get("id_token")
    if not id_token:
        return _fail("failed")

    key_set = await _key_set(request, doc["jwks_uri"])
    claims = _verify_id_token(
        id_token,
        key_set,
        client_id=settings.client_id,
        issuer=settings.issuer,
        nonce=str(hand.get("nonce", "")),
    )
    subject = str(claims.get("sub", ""))
    email = normalize_email(claims.get("email"))
    if email and claims.get("email_verified") is False:
        return _fail("unverified")
    if not subject:
        raise HTTPException(400, "SSO identity missing a subject")

    store = AuthStore(session)
    user = await store.get_user_by_identity(PROVIDER, subject)
    if user is None:
        if not settings.jit_provisioning:
            return _fail("noprovision")
        if not email_allowed(email or None, settings.email_domains):
            return _fail("notallowed")
        taken = {
            name
            for (name,) in (await session.execute(select(User.username))).all()
        }
        candidate = username_candidate(claims)
        username = with_collision_suffix(candidate, taken)
        display = str(
            claims.get("name") or claims.get("preferred_username") or username
        )
        role = (
            UserRole.OWNER
            if is_admin_email(email or None, settings.admin_email_set)
            else UserRole.MEMBER
        )
        user = await service.provision_user(
            username=username, display_name=display, role=role
        )
        await store.create_identity(
            user_id=user.id, provider=PROVIDER, subject=subject, email=email or None
        )
    else:
        if user.status != "active":
            return _fail("disabled")
        await store.touch_identity(PROVIDER, subject, now=utcnow())
    await session.commit()

    token = await service.issue_session(user.id, now=utcnow())
    await session.commit()
    resp = RedirectResponse("/", status_code=302)
    _set_session_cookie(resp, token, request)
    resp.delete_cookie(STATE_COOKIE, path="/api/auth/oidc")
    return resp
