"""OpenID Connect sign-in (authorization code flow with PKCE) and bearer tokens.

Written directly on httpx2 and joserfc so every step is visible and testable:

1. Discovery: ``<issuer>/.well-known/openid-configuration``.
2. Sign-in: redirect to the provider with ``state``, ``nonce`` and a PKCE
   challenge, all kept in the signed session.
3. Callback: check ``state``, exchange the code (with the PKCE verifier) for
   tokens, verify the ID token's signature against the provider's published
   keys, and check issuer, audience (our client ID), expiry and ``nonce``.
4. The configured claim (``preferred_username`` by default) is the user ID.

Bearer tokens from API clients are verified the same way, against
``api_audience`` instead of the client ID.
"""

from __future__ import annotations

import base64
import hashlib
import secrets
import time
from typing import Any, MutableMapping
from urllib.parse import urlencode

import httpx2
from joserfc import jwt
from joserfc.errors import JoseError
from joserfc.jwk import KeySet

from .config import AuthConfig


class SignInError(Exception):
    """Sign-in or token verification failed. The message is safe to show."""


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


class OidcClient:
    def __init__(self, config: AuthConfig, http: httpx2.Client | None = None,
                 *, cache_seconds: float = 3600.0, leeway: int = 60) -> None:
        self.config = config
        self.http = http or httpx2.Client(timeout=10.0)
        self.cache_seconds = cache_seconds
        self.leeway = leeway
        self._meta: dict | None = None
        self._meta_at = 0.0
        self._keys: KeySet | None = None
        self._keys_at = 0.0

    # ----- provider documents -----

    def metadata(self) -> dict:
        if self._meta is None or time.time() - self._meta_at > self.cache_seconds:
            url = f"{self.config.issuer}/.well-known/openid-configuration"
            try:
                r = self.http.get(url)
                r.raise_for_status()
                meta = r.json()
            except (httpx2.HTTPError, ValueError) as exc:
                raise SignInError("the sign-in provider could not be reached") from exc
            if meta.get("issuer", "").rstrip("/") != self.config.issuer:
                raise SignInError("the sign-in provider reported a different issuer")
            self._meta, self._meta_at = meta, time.time()
        return self._meta

    def _keyset(self, refresh: bool = False) -> KeySet:
        if refresh or self._keys is None or time.time() - self._keys_at > self.cache_seconds:
            try:
                r = self.http.get(self.metadata()["jwks_uri"])
                r.raise_for_status()
                self._keys = KeySet.import_key_set(r.json())
            except (httpx2.HTTPError, ValueError, KeyError, JoseError) as exc:
                raise SignInError("the sign-in provider's keys could not be read") from exc
            self._keys_at = time.time()
        return self._keys

    # ----- token checks -----

    def _verify(self, token: str, audience: str, nonce: str | None = None) -> dict[str, Any]:
        last: Exception | None = None
        for refresh in (False, True):            # one retry: keys may have rotated
            try:
                claims = jwt.decode(token, self._keyset(refresh=refresh),
                                    algorithms=["RS256", "ES256", "PS256"]).claims
                break
            except (JoseError, ValueError) as exc:
                last = exc
        else:
            raise SignInError("the token signature could not be verified") from last
        registry = jwt.JWTClaimsRegistry(
            leeway=self.leeway,
            iss={"essential": True, "value": self.config.issuer},
            aud={"essential": True, "value": audience},
            exp={"essential": True},
            **({"nonce": {"essential": True, "value": nonce}} if nonce is not None else {}))
        try:
            registry.validate(claims)
        except JoseError as exc:
            raise SignInError(f"the token was rejected ({exc.error})") from exc
        user = claims.get(self.config.user_claim)
        if not isinstance(user, str) or not user.strip():
            raise SignInError(f"the token has no {self.config.user_claim!r} claim")
        return claims

    # ----- browser sign-in -----

    def start(self, session: MutableMapping[str, Any]) -> str:
        """Prepare a sign-in and return the provider URL to redirect to."""
        state, nonce, verifier = (secrets.token_urlsafe(32) for _ in range(3))
        session["oidc"] = {"state": state, "nonce": nonce, "verifier": verifier,
                           "at": time.time()}
        challenge = _b64(hashlib.sha256(verifier.encode("ascii")).digest())
        query = urlencode({
            "response_type": "code", "client_id": self.config.client_id,
            "redirect_uri": self.config.redirect_url, "scope": self.config.scopes,
            "state": state, "nonce": nonce,
            "code_challenge": challenge, "code_challenge_method": "S256"})
        return f"{self.metadata()['authorization_endpoint']}?{query}"

    def finish(self, session: MutableMapping[str, Any], params: dict[str, str]) -> str:
        """Complete a sign-in from the callback's query parameters; return the user ID."""
        pending = session.pop("oidc", None)
        if "error" in params:
            raise SignInError(f"the sign-in provider refused: {params['error']}")
        if not pending or time.time() - pending.get("at", 0) > 600:
            raise SignInError("no sign-in in progress, or it took too long; try again")
        if not secrets.compare_digest(params.get("state", ""), pending["state"]):
            raise SignInError("the sign-in response did not match this browser")
        code = params.get("code")
        if not code:
            raise SignInError("the sign-in response had no code")
        try:
            r = self.http.post(self.metadata()["token_endpoint"], data={
                "grant_type": "authorization_code", "code": code,
                "redirect_uri": self.config.redirect_url,
                "client_id": self.config.client_id,
                "client_secret": self.config.client_secret,
                "code_verifier": pending["verifier"]})
            r.raise_for_status()
            id_token = r.json()["id_token"]
        except (httpx2.HTTPError, ValueError, KeyError) as exc:
            raise SignInError("the sign-in code could not be exchanged") from exc
        claims = self._verify(id_token, self.config.client_id, nonce=pending["nonce"])
        return claims[self.config.user_claim]

    def logout_url(self, return_to: str) -> str | None:
        end = self.metadata().get("end_session_endpoint")
        if not end:
            return None
        return f"{end}?{urlencode({'client_id': self.config.client_id, 'post_logout_redirect_uri': return_to})}"

    # ----- API clients -----

    def verify_bearer(self, token: str) -> str:
        if not self.config.api_audience:
            raise SignInError("bearer tokens are not accepted by this service")
        return self._verify(token, self.config.api_audience)[self.config.user_claim]
