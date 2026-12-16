"""Supabase login tokens (verified with public keys, no shared secret) and the AUTH_DISABLED safeguards. Offline:
tokens are signed with a throwaway key and the key list is faked."""
import base64
import hashlib
import hmac
import json
import time
import uuid
from types import SimpleNamespace

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

import main
from src.api import auth
from test_api import SECRET, client  # noqa: F401  (client is a fixture)

PROJECT = "https://proj.supabase.co"
ISSUER = f"{PROJECT}/auth/v1"
KEY = ec.generate_private_key(ec.SECP256R1())
OTHER_KEY = ec.generate_private_key(ec.SECP256R1())


class FakeJWKS:
    """Stands in for PyJWKClient: knows one public key, or fails like an unreachable key endpoint."""

    def __init__(self, keys=None, error=None):
        self.keys, self.error, self.fetches = keys or {"k1": KEY.public_key()}, error, 0

    def get_signing_key_from_jwt(self, token):
        self.fetches += 1
        if self.error:
            raise self.error
        kid = jwt.get_unverified_header(token).get("kid")
        if kid not in self.keys:
            raise jwt.PyJWKClientError("Unable to find a signing key that matches the token's kid")
        return SimpleNamespace(key=self.keys[kid])


def claims(**over):
    base = {"sub": str(uuid.uuid4()), "aud": "authenticated", "iss": ISSUER, "role": "authenticated",
            "exp": int(time.time()) + 600, "iat": int(time.time())}
    base.update(over)
    return {k: v for k, v in base.items() if v is not None}


def token(key=KEY, kid="k1", alg="ES256", **over):
    return jwt.encode(claims(**over), key, algorithm=alg, headers={"kid": kid})


def bearer(t):
    return {"Authorization": f"Bearer {t}"}


@pytest.fixture
def supabase(client, monkeypatch):
    """The API in Supabase mode with a fake key list."""
    monkeypatch.setenv("AUTH_MODE", "supabase")
    monkeypatch.setenv("SUPABASE_URL", PROJECT)
    fake = FakeJWKS()
    monkeypatch.setattr(auth, "jwks_client", lambda: fake)
    client.fake = fake
    return client


def create_session(client, headers):
    return client.post("/sessions/create", headers=headers)


# ---- the happy path and identity
def test_a_valid_supabase_token_is_accepted_and_its_sub_owns_the_session(supabase):
    sub = str(uuid.uuid4())
    r = create_session(supabase, bearer(token(sub=sub)))
    assert r.status_code == 200
    assert main.store.owner(r.json()["session_id"]) == sub


def test_two_supabase_users_cannot_see_each_others_sessions(supabase):
    alice, mallory = bearer(token()), bearer(token())
    sid = create_session(supabase, alice).json()["session_id"]
    assert supabase.get(f"/sessions/{sid}/history", headers=mallory).status_code == 404
    assert supabase.get(f"/sessions/{sid}/history", headers=alice).status_code != 404


def test_anonymous_sign_ins_are_real_users_with_their_own_id(supabase):
    r = create_session(supabase, bearer(token(is_anonymous=True)))
    assert r.status_code == 200


def test_health_and_root_stay_public(supabase):
    assert supabase.get("/health").status_code == 200 and supabase.get("/").status_code == 200
    assert supabase.fake.fetches == 0


# ---- everything that must be refused
FORGERIES = {
    "expired": lambda: token(exp=int(time.time()) - 10),
    "wrong audience": lambda: token(aud="somebody-else"),
    "wrong issuer": lambda: token(iss="https://evil.supabase.co/auth/v1"),
    "signed with a different key": lambda: token(key=OTHER_KEY),
    "the public anon role, not a user": lambda: token(role="anon"),
    "no sub": lambda: token(sub=None),
    "no expiry": lambda: token(exp=None),
    "no audience": lambda: token(aud=None),
    "no issuer": lambda: token(iss=None),
    "oversized sub": lambda: token(sub="x" * 300),
    "key id we don't know": lambda: token(kid="unknown"),
    "garbage": lambda: "not.a.jwt",
}


@pytest.mark.parametrize("name", sorted(FORGERIES))
def test_forged_or_wrong_tokens_are_401(supabase, name):
    r = create_session(supabase, bearer(FORGERIES[name]()))
    assert r.status_code == 401, name
    assert r.headers["www-authenticate"] == "Bearer"


def test_a_local_secret_token_is_not_accepted_in_supabase_mode(supabase):
    legacy = jwt.encode({"sub": "alice", "exp": time.time() + 600}, SECRET, algorithm="HS256")
    assert create_session(supabase, bearer(legacy)).status_code == 401


def test_the_algorithm_confusion_attack_is_rejected(supabase):
    """Sign an HS256 token using the PUBLIC key as the HMAC secret and claim it came from our key id."""
    public_pem = KEY.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
    b64 = lambda raw: base64.urlsafe_b64encode(raw).rstrip(b"=")
    head = b64(json.dumps({"alg": "HS256", "typ": "JWT", "kid": "k1"}).encode())
    body = b64(json.dumps(claims()).encode())
    sig = b64(hmac.new(public_pem, head + b"." + body, hashlib.sha256).digest())
    forged = (head + b"." + body + b"." + sig).decode()
    assert create_session(supabase, bearer(forged)).status_code == 401


def test_an_unsigned_alg_none_token_is_rejected(supabase):
    unsigned = jwt.encode(claims(), None, algorithm="none", headers={"kid": "k1"})
    assert create_session(supabase, bearer(unsigned)).status_code == 401


def test_no_token_is_401_and_does_not_fetch_keys(supabase):
    assert create_session(supabase, {}).status_code == 401
    assert supabase.post("/sessions/create", headers={"Authorization": "Basic abc"}).status_code == 401
    assert supabase.fake.fetches == 0


def test_an_unreachable_key_list_fails_closed_with_503(supabase, monkeypatch):
    monkeypatch.setattr(auth, "jwks_client", lambda: FakeJWKS(error=jwt.PyJWKClientConnectionError("down")))
    r = create_session(supabase, bearer(token()))
    assert r.status_code == 503 and "unavailable" in r.json()["detail"].lower()


# ---- configuration
def test_the_mode_defaults_to_supabase_only_when_a_project_url_is_known(monkeypatch):
    for name in ("AUTH_MODE", "SUPABASE_URL", "NEXT_PUBLIC_SUPABASE_URL"):
        monkeypatch.setenv(name, "")
    assert auth.auth_mode() == "local"
    monkeypatch.setenv("NEXT_PUBLIC_SUPABASE_URL", PROJECT + "/")             # the frontend's public variable works
    assert auth.auth_mode() == "supabase" and auth.supabase_url() == PROJECT   # trailing slash tidied
    monkeypatch.setenv("AUTH_MODE", "local")
    assert auth.auth_mode() == "local"                                          # explicit wins


def test_an_unknown_mode_is_an_error(monkeypatch):
    monkeypatch.setenv("AUTH_MODE", "oauth")
    with pytest.raises(RuntimeError, match="AUTH_MODE"):
        auth.auth_mode()


def test_supabase_mode_without_a_url_refuses_to_start(monkeypatch):
    monkeypatch.setenv("AUTH_MODE", "supabase")
    monkeypatch.setenv("SUPABASE_URL", "")
    monkeypatch.setenv("NEXT_PUBLIC_SUPABASE_URL", "")
    with pytest.raises(RuntimeError, match="SUPABASE_URL"):
        auth.validate_auth_config()


def test_the_key_list_url_comes_from_the_project_url_and_is_cached(monkeypatch):
    monkeypatch.setenv("SUPABASE_URL", PROJECT)
    first = auth.jwks_client()
    assert first.uri == f"{PROJECT}/auth/v1/.well-known/jwks.json" and auth.jwks_client() is first


# ---- AUTH_DISABLED can only be used on a local machine
@pytest.mark.parametrize("env", ["", "production", "prod", "staging", "render", "anything"])
@pytest.mark.parametrize("flag", ["true", "TRUE", " true "])
def test_disabled_auth_outside_a_local_environment_refuses_to_start(monkeypatch, env, flag):
    monkeypatch.setenv("AUTH_DISABLED", flag)
    monkeypatch.setenv("APP_ENV", env)
    with pytest.raises(RuntimeError, match="AUTH_DISABLED"):
        auth.validate_auth_config()


@pytest.mark.parametrize("env", ["local", "dev", "development", "test", "LOCAL"])
def test_disabled_auth_is_allowed_locally_and_logs_a_warning(monkeypatch, caplog, env):
    monkeypatch.setenv("AUTH_DISABLED", "true")
    monkeypatch.setenv("APP_ENV", env)
    with caplog.at_level("WARNING"):
        auth.validate_auth_config()
    assert "AUTHENTICATION IS DISABLED" in caplog.text


@pytest.mark.parametrize("flag", ["", "false", "0", "no", "off"])
def test_anything_but_true_leaves_authentication_on(monkeypatch, flag):
    monkeypatch.setenv("AUTH_DISABLED", flag)
    monkeypatch.setenv("APP_ENV", "production")
    auth.validate_auth_config()                                                 # no error: auth is simply enabled
    assert auth.auth_disabled() is False


def test_even_if_startup_is_bypassed_the_flag_does_not_open_the_api_outside_local(client, monkeypatch):
    monkeypatch.setenv("AUTH_DISABLED", "true")
    monkeypatch.setenv("APP_ENV", "production")
    r = client.get("/sessions/count")
    assert r.status_code == 503 and "misconfigured" in r.json()["detail"]
    assert client.post("/sessions/create").status_code == 503                   # nobody becomes dev-user


def test_locally_the_flag_still_works_as_before(client, monkeypatch):
    monkeypatch.setenv("AUTH_DISABLED", "true")
    monkeypatch.setenv("APP_ENV", "local")
    r = client.post("/sessions/create")
    assert r.status_code == 200 and main.store.owner(r.json()["session_id"]) == "dev-user"


# ---- local mode is unchanged
def test_local_mode_still_needs_its_secret_and_a_valid_token(client, monkeypatch):
    good = jwt.encode({"sub": "alice", "exp": time.time() + 600}, SECRET, algorithm="HS256")
    assert create_session(client, bearer(good)).status_code == 200
    assert create_session(client, {}).status_code == 401
    monkeypatch.setenv("AUTH_JWT_SECRET", "")
    assert create_session(client, bearer(good)).status_code == 503
