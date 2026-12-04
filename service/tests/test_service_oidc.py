"""OIDC sign-in and bearer tokens against a fake identity provider inside the test."""

import time
from urllib.parse import parse_qs, urlparse

import httpx2
import pytest
from fastapi.testclient import TestClient
from joserfc import jwt
from joserfc.jwk import RSAKey

from mfg_contracts import AccessDenied, JsonlLog
from mfg_service import AuthConfig, build
from service_helpers import config, staff

ISSUER = "https://idp.example"
CLIENT = "site-service"
API_AUD = "site-api"


class FakeIdP:
    """Discovery, keys and a token endpoint, served through an httpx2 mock transport."""

    def __init__(self):
        self.key = RSAKey.generate_key(2048, parameters={"kid": "k1"})
        self.other_key = RSAKey.generate_key(2048, parameters={"kid": "k1"})
        self.next_claims = {}
        self.last_token_request = None
        self.sign_with = self.key

    def token(self, **claims):
        base = {"iss": ISSUER, "aud": CLIENT, "exp": int(time.time()) + 300,
                "iat": int(time.time()), "preferred_username": "eng-1"}
        base.update(claims)
        return jwt.encode({"alg": "RS256", "kid": "k1"}, base, self.sign_with)

    def handler(self, request: httpx2.Request) -> httpx2.Response:
        path = request.url.path
        if path == "/.well-known/openid-configuration":
            return httpx2.Response(200, json={
                "issuer": ISSUER, "authorization_endpoint": f"{ISSUER}/authorize",
                "token_endpoint": f"{ISSUER}/token", "jwks_uri": f"{ISSUER}/jwks",
                "end_session_endpoint": f"{ISSUER}/logout"})
        if path == "/jwks":
            return httpx2.Response(200, json={"keys": [self.key.as_dict(private=False)]})
        if path == "/token":
            self.last_token_request = parse_qs(request.content.decode())
            return httpx2.Response(200, json={"id_token": self.token(**self.next_claims),
                                              "token_type": "Bearer"})
        return httpx2.Response(404)


@pytest.fixture
def idp():
    return FakeIdP()


@pytest.fixture
def client(tmp_path, idp):
    auth = AuthConfig(mode="oidc", issuer=ISSUER, client_id=CLIENT, client_secret="secret",
                      redirect_url="https://site.example/auth/callback", api_audience=API_AUD)
    cfg = config(tmp_path, auth=auth, host="0.0.0.0")
    app = build(cfg, run_loop=False, oidc_http=httpx2.Client(
        transport=httpx2.MockTransport(idp.handler)))
    with app.state.runner.locked() as site:
        staff(site)
    return TestClient(app)


def sign_in(client, idp, *, state=None, **claims):
    r = client.get("/login", follow_redirects=False)
    assert r.status_code == 303
    url = urlparse(r.headers["location"])
    q = {k: v[0] for k, v in parse_qs(url.query).items()}
    assert url.netloc == "idp.example" and q["code_challenge_method"] == "S256"
    assert q["client_id"] == CLIENT and q["redirect_uri"].endswith("/auth/callback")
    idp.next_claims = {"nonce": q["nonce"], **claims}
    return client.get("/auth/callback", params={"code": "abc", "state": state or q["state"]},
                      follow_redirects=False)


def test_sign_in_with_pkce_and_nonce(client, idp):
    r = sign_in(client, idp)
    assert r.status_code == 303 and r.headers["location"] == "/"
    sent = idp.last_token_request
    assert sent["code"] == ["abc"] and len(sent["code_verifier"][0]) >= 43
    me = client.get("/api/v1/me").json()
    assert me["user_id"] == "eng-1" and "draft_recipe" in me["permissions"]


@pytest.mark.parametrize("claims, state, message", [
    ({}, "wrong-state", "did not match this browser"),
    ({"nonce": "other"}, None, "rejected"),
    ({"aud": "someone-else"}, None, "rejected"),
    ({"iss": "https://evil.example"}, None, "rejected"),
    ({"exp": int(time.time()) - 3600}, None, "rejected"),
    ({"preferred_username": None}, None, "preferred_username"),
])
def test_bad_sign_ins_are_refused(client, idp, claims, state, message):
    r = sign_in(client, idp, state=state, **claims)
    assert r.status_code == 401 and message in r.text
    assert client.get("/api/v1/me").status_code == 401


def test_a_token_signed_by_another_key_is_refused(client, idp):
    idp.sign_with = idp.other_key
    r = sign_in(client, idp)
    assert r.status_code == 401 and "signature" in r.text


def test_signed_in_user_without_an_account_is_refused_and_recorded(client, idp, tmp_path):
    r = sign_in(client, idp, preferred_username="stranger")
    assert r.status_code == 403 and "has no account" in r.text
    with client.app.state.runner.locked() as site:
        denied = site.store.log("access").find(AccessDenied)
    assert (denied[-1].actor, denied[-1].action) == ("stranger", "sign_in")


def test_bearer_tokens_for_api_clients(client, idp):
    good = idp.token(aud=API_AUD, preferred_username="approver-1")
    r = client.get("/api/v1/me", headers={"Authorization": f"Bearer {good}"})
    assert r.status_code == 200 and r.json()["user_id"] == "approver-1"
    assert "csrf" not in r.json()
    # bearer requests need no CSRF token
    r = client.post("/api/v1/changes", headers={"Authorization": f"Bearer {good}"},
                    json={"target_kind": "recipe", "target_id": "X@1", "summary": "s"})
    assert r.status_code == 403 and "lacks 'propose:recipe'" in r.json()["detail"]
    wrong_aud = idp.token(preferred_username="approver-1")          # the browser client's
    r = client.get("/api/v1/me", headers={"Authorization": f"Bearer {wrong_aud}"})
    assert r.status_code == 401 and r.headers["www-authenticate"] == "Bearer"
    r = client.get("/api/v1/me", headers={"Authorization": "Bearer not-a-token"})
    assert r.status_code == 401


def test_sign_out_ends_the_session(client, idp):
    sign_in(client, idp)
    csrf = client.get("/api/v1/me").json()["csrf"]
    r = client.post("/logout", data={"csrf": csrf}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith(f"{ISSUER}/logout")
    assert client.get("/api/v1/me").status_code == 401
