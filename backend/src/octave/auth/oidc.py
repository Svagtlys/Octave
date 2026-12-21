"""OIDC SSO — settings and pure claim mapping (authentik-compatible RP).

Disabled unless ``OCTAVE_OIDC_ISSUER`` + ``OCTAVE_OIDC_CLIENT_ID`` are set.
The wire protocol lives in ``octave.routes.oidc``; everything here is pure
so provisioning policy can be unit-tested without a network.

Security posture (deliberate):
- JIT provisioning is ON by default but gated on a *verified* email and the
  optional ``allowed_email_domains`` list.
- We never auto-link an OIDC identity to an existing local account by
  email — a compromised identity provider could otherwise claim a local
  username. Subjects are the only link.
- ``admin_emails`` grants the OWNER role at JIT time only; flipping the
  env later never silently re-roles existing users.
"""

from __future__ import annotations

import re

from pydantic_settings import BaseSettings, SettingsConfigDict

__all__ = [
    "OidcSettings",
    "email_allowed",
    "is_admin_email",
    "normalize_email",
    "username_candidate",
    "with_collision_suffix",
]

_USERNAME_SAFE = re.compile(r"[^a-z0-9._-]+")


class OidcSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="OCTAVE_OIDC_", env_file=".env", extra="ignore"
    )

    issuer: str = ""
    """Provider ``issuer`` URL; discovery happens at ``<issuer>/.well-known/
    openid-configuration``. For authentik this is the per-application
    URL, e.g. ``https://auth.example/application/o/octave/``."""

    client_id: str = ""
    client_secret: str = ""
    scopes: str = "openid profile email"

    allowed_email_domains: str = ""
    """Comma-separated allow-list (``rhythmichome.xyz``). Empty = allow any
    verified email. Enforced only at JIT provisioning."""

    admin_emails: str = ""
    """Comma-separated emails granted the OWNER role when JIT-created."""

    jit_provisioning: bool = True
    """False: only users whose identity row was pre-linked (by an admin)
    may sign in; everyone else is refused."""

    redirect_uri: str = ""
    """Exact override for the OIDC ``redirect_uri``. Empty = derived from
    the request (scheme behind proxies comes from ``X-Forwarded-Proto``)."""

    @property
    def enabled(self) -> bool:
        return bool(self.issuer and self.client_id)

    @property
    def email_domains(self) -> list[str]:
        return [
            d.strip().lower()
            for d in self.allowed_email_domains.split(",")
            if d.strip()
        ]

    @property
    def admin_email_set(self) -> set[str]:
        return {e.strip().lower() for e in self.admin_emails.split(",") if e.strip()}


def normalize_email(email: str | None) -> str:
    """Lowercase + strip; '' for anything unusable. (Authentik sends
    ``email`` verified with the domain; we lowercase for policy checks.)"""
    return (email or "").strip().lower()


def email_allowed(email: str | None, domains: list[str]) -> bool:
    if not domains:
        return bool(normalize_email(email))
    addr = normalize_email(email)
    _, _, domain = addr.partition("@")
    return domain in domains


def is_admin_email(email: str | None, admin_emails: set[str]) -> bool:
    return bool(admin_emails) and normalize_email(email) in admin_emails


def username_candidate(claims: dict) -> str:
    """preferred_username → email local-part → 'user', sanitized to the
    username pattern ``[a-z0-9._-]{2,32}`` (the store's own contract)."""
    raw = str(
        claims.get("preferred_username")
        or str(claims.get("email") or "").partition("@")[0]
        or "user"
    )
    cleaned = _USERNAME_SAFE.sub("-", raw.strip().lower()).strip("-._")[:32]
    return cleaned if len(cleaned) >= 2 else "user"


def with_collision_suffix(base: str, taken: set[str]) -> str:
    """base, base.2, base.3 — the collision convention the auth schema
    migration documented for JIT usernames."""
    if base not in taken:
        return base
    n = 2
    while f"{base}.{n}" in taken:
        n += 1
    stem = base[: 32 - len(f".{n}")]
    return f"{stem}.{n}"
