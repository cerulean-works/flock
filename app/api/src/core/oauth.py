"""The providers people sign in with, Google and GitHub, and what each says about who they are.
The flow around them is in ``api/oauth.py``."""

import time
import urllib.request
from dataclasses import dataclass
from typing import Any, ClassVar, Literal, NamedTuple
from urllib.parse import urlencode

import jwt
import orjson

from app.api.src import telemetry
from app.api.src.settings import Settings

log = telemetry.logger(__name__)


class Client(NamedTuple):
    """Flock's own registration with a provider."""

    id: str
    secret: str


@dataclass(frozen=True)
class Identity:
    """Who a provider says signed in: its own id for them, and an email address it verified."""

    sub: str
    email: str
    name: str


class Refused(Exception):
    """A sign-in that can't go on: a ``reason`` for the dashboard, and a message for people."""

    def __init__(self, reason: str, message: str) -> None:
        super().__init__(message)
        self.reason = reason


class Provider:
    """A place to sign in with. What differs between them is below; the flow is the same."""

    NAME: ClassVar[Literal["google", "github"]]
    LABEL: ClassVar[str]
    AUTHORIZE_URL: ClassVar[str]
    TOKEN_URL: ClassVar[str]
    SCOPE: ClassVar[str]
    COOKIE_TTL: ClassVar[int] = 600

    @classmethod
    def client(cls, settings: Settings) -> Client | None:
        """The OAuth client, or None when it isn't configured."""
        client_id = getattr(settings, f"{cls.NAME}_client_id")
        secret = getattr(settings, f"{cls.NAME}_client_secret")
        return Client(client_id, secret) if client_id and secret else None

    @classmethod
    def cookie(cls) -> tuple[str, str]:
        """The name and path of the cookie holding a sign-in on its way."""
        return f"flock_{cls.NAME}_signin", f"/api/v1/auth/{cls.NAME}"

    @classmethod
    def redirect_uri(cls, settings: Settings, base_url: str) -> str:
        """Where the provider sends the browser back: by default through the dashboard, which
        proxies ``/api/v1/auth/{provider}/*`` here, so Flock itself needn't be reachable from
        browsers. ``base_url`` is this server's, for want of a public one."""
        base = settings.web_url or settings.api_public_url or base_url
        default = f"{base.rstrip('/')}/api/v1/auth/{cls.NAME}/callback"
        return getattr(settings, f"{cls.NAME}_redirect_url") or default

    @classmethod
    def tokens(cls, client: Client, code: str, verifier: str, redirect_uri: str) -> dict:
        """What the token endpoint gives for ``code``."""
        body = urlencode(
            {
                "code": code,
                "client_id": client.id,
                "client_secret": client.secret,
                "redirect_uri": redirect_uri,
                "grant_type": "authorization_code",
                "code_verifier": verifier,
            }
        ).encode()
        headers = {
            "content-type": "application/x-www-form-urlencoded",
            "accept": "application/json",
        }
        return fetch(urllib.request.Request(cls.TOKEN_URL, data=body, headers=headers))

    @classmethod
    def identity(cls, client: Client, tokens: dict, nonce: str) -> Identity:
        """Who ``tokens`` belong to; ``Refused`` when the provider's answer won't do."""
        raise NotImplementedError


def fetch(request: urllib.request.Request) -> Any:
    with urllib.request.urlopen(request, timeout=10) as resp:
        return orjson.loads(resp.read())


class Google(Provider):
    NAME = "google"
    LABEL = "Google"
    AUTHORIZE_URL = "https://accounts.google.com/o/oauth2/v2/auth"
    TOKEN_URL = "https://oauth2.googleapis.com/token"
    SCOPE = "openid email profile"
    ISSUERS: ClassVar[tuple[str, ...]] = ("https://accounts.google.com", "accounts.google.com")

    @classmethod
    def identity(cls, client: Client, tokens: dict, nonce: str) -> Identity:
        # The token came straight from Google's token endpoint over TLS, which authenticates it
        # (OpenID Connect Core 3.1.3.7): its signature needn't be checked. Claims are, below.
        claims = jwt.decode(tokens["id_token"], options={"verify_signature": False})
        audience = claims.get("aud")
        if (
            claims.get("iss") not in cls.ISSUERS
            or client.id not in (audience if isinstance(audience, list) else [audience])
            or float(claims.get("exp") or 0) < time.time()
            or claims.get("nonce") != nonce
            or not claims.get("sub")
            or not claims.get("email")
        ):
            log.warning("Google's answer could not be verified")
            raise Refused("google", "Google's answer could not be verified")
        if claims.get("email_verified") is not True:
            raise Refused("unverified", "your Google account's email address is not verified")
        return Identity(claims["sub"], claims["email"], claims.get("name") or claims["email"])


class GitHub(Provider):
    """GitHub has no ID token, so its API says who signed in. The access token is used for that
    and then forgotten: Flock keeps none and does nothing on GitHub (053)."""

    NAME = "github"
    LABEL = "GitHub"
    AUTHORIZE_URL = "https://github.com/login/oauth/authorize"
    TOKEN_URL = "https://github.com/login/oauth/access_token"
    API_URL: ClassVar[str] = "https://api.github.com"
    SCOPE = "user:email"

    @classmethod
    def identity(cls, client: Client, tokens: dict, nonce: str) -> Identity:
        # A refused code is answered 200 with an ``error`` and no token: a KeyError here.
        headers = {
            "authorization": f"Bearer {tokens['access_token']}",
            "accept": "application/vnd.github+json",
            "user-agent": "flock",
        }
        user, emails = (
            fetch(urllib.request.Request(f"{cls.API_URL}{path}", headers=headers))
            for path in ("/user", "/user/emails")
        )
        # The profile's own ``email`` is whatever they typed; only this list says it's verified.
        email = next((e["email"] for e in emails if e["primary"] and e["verified"]), None)
        if email is None:
            raise Refused("unverified", "your GitHub account's email address is not verified")
        # The id, not the login: a login can be given up and taken by someone else.
        return Identity(str(int(user["id"])), email, user.get("name") or user["login"])


PROVIDERS: dict[str, type[Provider]] = {p.NAME: p for p in (Google, GitHub)}
