"""Bearer-token authentication for the FairQuote API.

Two modes, chosen by AUTH_MODE. If it is not set: "supabase" when a Supabase URL is configured, otherwise "local".

supabase  Tokens issued by Supabase Auth (a real login: each person has their own user id). They are verified
          against the project's PUBLIC signing keys, fetched from <SUPABASE_URL>/auth/v1/.well-known/jwks.json
          and cached. There is no shared secret: this service can verify tokens but cannot create them.
local     HS256 tokens signed with AUTH_JWT_SECRET. For development, tests and the Streamlit prototype. Anyone
          holding the secret can mint a token for any user, so it is not for a deployed service.

In both modes the `sub` claim is the customer id that owns sessions. This module only verifies tokens.

AUTH_DISABLED=true (every request runs as "dev-user") is honoured ONLY when APP_ENV is local, dev, development or
test. Anywhere else the service refuses to start (validate_auth_config) and, as a second line of defence, answers
503 to every request. A copied .env therefore can't turn authentication off in a deployment.
"""
import logging
import os
import threading
from dataclasses import dataclass
from typing import Dict, Optional

import jwt
from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

logger = logging.getLogger(__name__)

_bearer = HTTPBearer(auto_error=False)

LOCAL_ENVS = {"local", "dev", "development", "test"}
SUPABASE_AUDIENCE = "authenticated"
SUPABASE_ALGORITHMS = ["ES256", "RS256"]       # asymmetric only: HS256 is never accepted in supabase mode
JWKS_CACHE_SECONDS = 3600
JWKS_TIMEOUT_SECONDS = 5


@dataclass(frozen=True)
class Principal:
    user_id: str


# ---- configuration
def _env(name: str) -> str:
    return (os.getenv(name) or "").strip().strip('"').strip("'")


def supabase_url() -> Optional[str]:
    """SUPABASE_URL, or the NEXT_PUBLIC_ one the frontend already has (it is a public value)."""
    url = _env("SUPABASE_URL") or _env("NEXT_PUBLIC_SUPABASE_URL")
    return url.rstrip("/") or None


def auth_mode() -> str:
    mode = _env("AUTH_MODE").lower()
    if mode in ("supabase", "local"):
        return mode
    if mode:
        raise RuntimeError(f"AUTH_MODE must be 'supabase' or 'local', got {mode!r}")
    return "supabase" if supabase_url() else "local"


def auth_disabled() -> bool:
    return _env("AUTH_DISABLED").lower() == "true"


def app_env() -> str:
    return _env("APP_ENV").lower()


def validate_auth_config() -> None:
    """Call once at startup: refuse configurations that would leave the API open or unable to verify anyone."""
    if auth_disabled():
        if app_env() not in LOCAL_ENVS:
            raise RuntimeError(
                "AUTH_DISABLED=true is only allowed when APP_ENV is one of "
                f"{sorted(LOCAL_ENVS)} (it is {app_env() or 'not set'!r}). Remove AUTH_DISABLED, or set "
                "APP_ENV=local on your own machine. It must never be on in a deployment."
            )
        logger.warning("AUTHENTICATION IS DISABLED (APP_ENV=%s): every request runs as 'dev-user'", app_env())
        return
    mode = auth_mode()
    if mode == "supabase" and not supabase_url():
        raise RuntimeError("AUTH_MODE=supabase needs SUPABASE_URL (or NEXT_PUBLIC_SUPABASE_URL)")
    if mode == "local" and not _env("AUTH_JWT_SECRET"):
        logger.error("AUTH_MODE=local but AUTH_JWT_SECRET is not set: every request will be rejected")
    logger.info("Authentication mode: %s", mode)


# ---- verification
_jwks_clients: Dict[str, "jwt.PyJWKClient"] = {}
_jwks_lock = threading.Lock()


def jwks_client() -> "jwt.PyJWKClient":
    """One cached client per Supabase project. Keys are re-fetched at most hourly, or once for an unknown key id."""
    url = f"{supabase_url()}/auth/v1/.well-known/jwks.json"
    with _jwks_lock:
        if url not in _jwks_clients:
            _jwks_clients[url] = jwt.PyJWKClient(
                url, cache_keys=True, lifespan=JWKS_CACHE_SECONDS, timeout=JWKS_TIMEOUT_SECONDS)
        return _jwks_clients[url]


def _unauthorized(detail: str) -> HTTPException:
    return HTTPException(status_code=401, detail=detail, headers={"WWW-Authenticate": "Bearer"})


def _verify_supabase(token: str) -> dict:
    base = supabase_url()
    try:
        key = jwks_client().get_signing_key_from_jwt(token).key
    except jwt.PyJWKClientConnectionError:
        # Can't reach the key list: fail closed, but say it isn't the caller's fault.
        logger.error("Could not fetch Supabase signing keys")
        raise HTTPException(status_code=503, detail="Authentication service unavailable")
    except jwt.PyJWTError:
        raise _unauthorized("Invalid or expired token")
    try:
        claims = jwt.decode(
            token, key, algorithms=SUPABASE_ALGORITHMS,
            audience=SUPABASE_AUDIENCE, issuer=f"{base}/auth/v1",
            options={"require": ["sub", "exp", "aud", "iss"]},
        )
    except jwt.PyJWTError:
        raise _unauthorized("Invalid or expired token")
    if claims.get("role") != "authenticated":              # the public anon key is not a user
        raise _unauthorized("Invalid token")
    return claims


def _verify_local(token: str) -> dict:
    secret = _env("AUTH_JWT_SECRET")
    if not secret:
        # Fail closed: a missing secret must not turn into "no auth".
        logger.error("AUTH_JWT_SECRET is not set; rejecting request")
        raise HTTPException(status_code=503, detail="Authentication is not configured")
    try:
        return jwt.decode(token, secret, algorithms=["HS256"], options={"require": ["sub", "exp"]})
    except jwt.PyJWTError:
        raise _unauthorized("Invalid or expired token")


def get_current_user(
    creds: Optional[HTTPAuthorizationCredentials] = Depends(_bearer),
) -> Principal:
    if auth_disabled():
        if app_env() not in LOCAL_ENVS:
            # validate_auth_config() stops the service starting like this; this covers it being bypassed.
            logger.error("AUTH_DISABLED is set outside a local environment; rejecting every request")
            raise HTTPException(status_code=503, detail="Authentication is misconfigured")
        return Principal(user_id="dev-user")

    mode = auth_mode()
    if mode == "local" and not _env("AUTH_JWT_SECRET"):
        logger.error("AUTH_JWT_SECRET is not set; rejecting request")
        raise HTTPException(status_code=503, detail="Authentication is not configured")
    if creds is None:
        raise _unauthorized("Missing bearer token")

    claims = _verify_supabase(creds.credentials) if mode == "supabase" else _verify_local(creds.credentials)
    sub = claims.get("sub")
    if not isinstance(sub, str) or not sub or len(sub) > 256:
        raise _unauthorized("Invalid token subject")
    return Principal(user_id=sub)
