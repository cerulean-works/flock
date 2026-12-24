"""Signing in with a provider (Google, GitHub): the OAuth authorization-code flow (with PKCE), run
by the server.

``start`` keeps the flow's secrets in a signed cookie, so it needs no server-side state and
survives restarts. The callback redirects to the dashboard with a one-time code, which the
dashboard exchanges for tokens.
"""

import asyncio
import base64
import hashlib
import hmac
import secrets
import time
from typing import Literal
from urllib.parse import quote, urlencode

import jwt
from fastapi import APIRouter, Request
from fastapi.responses import RedirectResponse, Response
from opentelemetry.trace import SpanKind

from app.api.src import telemetry
from app.api.src.api.auth import CodeBody, signed_in
from app.api.src.api.deps import APIError, StoreDep, app_link
from app.api.src.core.errors import Conflict, Forbidden, NotFound
from app.api.src.core.oauth import PROVIDERS, Client, Identity, Provider, Refused
from app.api.src.settings import Settings

log = telemetry.logger(__name__)

router = APIRouter(prefix="/api/v1", tags=["auth"])

ProviderName = Literal["google", "github"]

CODE_COOKIE = "flock_code"


def configured(name: ProviderName, settings: Settings) -> tuple[type[Provider], Client]:
    provider = PROVIDERS[name]
    client = provider.client(settings)
    if client is None:
        raise APIError(404, f"{provider.LABEL} sign-in is not configured")
    return provider, client


@router.get("/auth/{provider}/start")
async def oauth_start(
    provider: ProviderName, request: Request, store: StoreDep, invite: str | None = None
) -> Response:
    """Redirect to the provider's sign-in; ``invite`` accepts an invitation on the way."""
    settings = store.settings
    chosen, client = configured(provider, settings)
    state, nonce, verifier = (secrets.token_urlsafe(32) for _ in range(3))
    challenge = hashlib.sha256(verifier.encode()).digest()
    redirect_uri = chosen.redirect_uri(settings, str(request.base_url))
    params = {
        "client_id": client.id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": chosen.SCOPE,
        "state": state,
        "nonce": nonce,
        "code_challenge": base64.urlsafe_b64encode(challenge).rstrip(b"=").decode(),
        "code_challenge_method": "S256",
        "prompt": "select_account",
    }
    flow = {
        "typ": chosen.NAME,
        "state": state,
        "nonce": nonce,
        "verifier": verifier,
        "invite": invite,
        "exp": int(time.time()) + chosen.COOKIE_TTL,
    }
    response = RedirectResponse(f"{chosen.AUTHORIZE_URL}?{urlencode(params)}", status_code=302)
    cookie, path = chosen.cookie()
    response.set_cookie(
        cookie,
        jwt.encode(flow, store.accounts.secret, algorithm="HS256"),
        path=path,
        max_age=chosen.COOKIE_TTL,
        secure=redirect_uri.startswith("https:"),
        httponly=True,
        samesite="lax",
    )
    return response


@router.get("/auth/{provider}/callback")
async def oauth_callback(
    provider: ProviderName,
    request: Request,
    store: StoreDep,
    code: str = "",
    state: str = "",
    error: str = "",
) -> Response:
    """Where the provider sends the browser back. Redirects to the dashboard's
    ``auth/{provider}`` page with a one-time ``code``, or to its ``login`` page with an
    ``error``."""
    chosen, client = configured(provider, store.settings)
    ours = None
    try:
        if error:
            raise Refused(chosen.NAME, f"{chosen.LABEL} sign-in failed: {error}")
        ours = await finish(chosen, client, request, store, code, state)
        page = f"auth/{chosen.NAME}?code={ours}"
    except Refused as exc:
        # Not the message: it can name the account's email.
        log.info("sign-in refused", method=chosen.NAME, reason=exc.reason)
        page = f"login?error={exc.reason}&message={quote(str(exc))}"
    response = RedirectResponse(app_link(request, store, page), status_code=302)
    cookie, path = chosen.cookie()
    response.delete_cookie(cookie, path=path)
    if ours is not None:
        # The dashboard takes the code only from the browser that has it here too: a link with
        # someone else's code would sign its reader in as them.
        response.set_cookie(
            CODE_COOKIE,
            ours,
            max_age=60,
            secure=chosen.redirect_uri(store.settings, str(request.base_url)).startswith("https:"),
            httponly=True,
            samesite="lax",
        )
    return response


async def finish(
    provider: type[Provider],
    client: Client,
    request: Request,
    store: StoreDep,
    code: str,
    state: str,
) -> str:
    """Check what came back and sign the account in; returns a one-time code for it."""
    accounts = store.accounts
    try:
        flow = jwt.decode(
            request.cookies.get(provider.cookie()[0], ""),
            accounts.secret,
            algorithms=["HS256"],
        )
    except jwt.InvalidTokenError:
        raise Refused("expired", "the sign-in took too long or was started elsewhere") from None
    if flow.get("typ") != provider.NAME or not hmac.compare_digest(str(flow.get("state")), state):
        raise Refused("state", "the sign-in was not started here")
    redirect_uri = provider.redirect_uri(store.settings, str(request.base_url))

    def ask() -> Identity:  # blocking: run in a thread
        tokens = provider.tokens(client, code, flow["verifier"], redirect_uri)
        return provider.identity(client, tokens, flow["nonce"])

    try:
        with telemetry.span(f"{provider.NAME} sign-in", kind=SpanKind.CLIENT):
            identity = await asyncio.to_thread(ask)
    except (OSError, KeyError, TypeError, ValueError, jwt.PyJWTError) as exc:
        log.warning("sign-in code exchange failed", method=provider.NAME, error=exc)
        raise Refused(provider.NAME, f"{provider.LABEL} did not confirm the sign-in") from exc
    invite = None
    if flow.get("invite"):
        invite = await accounts.find_invite(flow["invite"])
        if invite is None:
            raise Refused("invite", "this invitation is invalid, expired or already used")
    try:
        user = await accounts.provider_user(
            provider.NAME, identity.sub, identity.email, identity.name, invite
        )
    except (Forbidden, Conflict, NotFound) as exc:
        raise Refused("forbidden", str(exc)) from exc
    return await accounts.issue_code(user)


@router.post("/auth/{provider}/exchange")
async def oauth_exchange(provider: ProviderName, body: CodeBody, store: StoreDep) -> Response:
    """Tokens for the one-time code a sign-in ended with (valid for a minute)."""
    user = await store.accounts.redeem_code(body.code)
    if user is None:
        raise APIError(401, "invalid or expired sign-in code")
    return await signed_in(store, user, method=provider)
