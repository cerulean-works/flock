"""Signing in with GitHub (051): anyone may, and a new account belongs to no organization."""

from __future__ import annotations

import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import TYPE_CHECKING, Any
from urllib.parse import parse_qs, urlparse

import orjson
import pytest

from app.api.src.core.oauth import GitHub

if TYPE_CHECKING:
    from tests.app.conftest import Flocks, FlockServer

APP_URL = "https://ui.test"
AUTH = "/api/v1/auth/github"
SETTINGS: dict[str, Any] = {
    "github_client_id": "client-id",
    "github_client_secret": "client-secret",
    "web_url": APP_URL,
}


class FakeGitHub:
    """GitHub's token endpoint and API, for one person at a time."""

    def __init__(self) -> None:
        self.token: dict = {"access_token": "gho_x", "token_type": "bearer"}
        self.user: dict = {}
        self.emails: list[dict] = []
        self.exchanges: list[dict[str, str]] = []
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def answer(self, body: Any, status: int = 200) -> None:
                data = orjson.dumps(body)
                self.send_response(status)
                self.send_header("content-length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_POST(self) -> None:
                form = parse_qs(self.rfile.read(int(self.headers["content-length"])).decode())
                fake.exchanges.append({key: values[0] for key, values in form.items()})
                self.answer(fake.token)

            def do_GET(self) -> None:
                if self.headers["authorization"] != "Bearer gho_x":
                    self.answer({"message": "Bad credentials"}, 401)
                else:
                    self.answer({"/user": fake.user, "/user/emails": fake.emails}[self.path])

            def log_message(self, format: str, *args: Any) -> None:
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(
            target=lambda: self.server.serve_forever(poll_interval=0.01), daemon=True
        )
        self.thread.start()
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"

    def person(self, id: int, email: str, verified: bool = True, name: str | None = "Mei") -> None:
        self.user = {"id": id, "login": "mei-lin", "name": name, "email": "typed@by.hand"}
        self.emails = [
            {"email": "other@x.io", "primary": False, "verified": True},
            {"email": email, "primary": True, "verified": verified},
        ]

    def sign_in(
        self,
        flock: FlockServer,
        state: str | None = None,
        cookie: bool = True,
        invite: str | None = None,
    ) -> str:
        """Run the browser's side of a sign-in; returns where the callback redirects to."""
        browser = flock.anonymous()
        params = {"invite": invite} if invite else {}
        started = browser.request("GET", f"{AUTH}/start", params=params)
        assert started.status == 302, started.body
        location = urlparse(started.headers["location"])
        assert f"{location.scheme}://{location.netloc}{location.path}" == GitHub.AUTHORIZE_URL
        query = {key: values[0] for key, values in parse_qs(location.query).items()}
        assert query["redirect_uri"] == f"{APP_URL}{AUTH}/callback"
        assert (query["scope"], query["code_challenge_method"]) == ("user:email", "S256")
        headers = {"Cookie": started.headers["set-cookie"].partition(";")[0]} if cookie else None
        back = browser.get(
            f"{AUTH}/callback", headers=headers, code="c", state=state or query["state"]
        )
        assert back.status == 302, back.body
        self.cookies = back.headers["set-cookie"]
        return back.headers["location"]

    def session(self, flock: FlockServer, invite: str | None = None) -> dict:
        location = self.sign_in(flock, invite=invite)
        assert location.startswith(f"{APP_URL}/auth/github?code="), location
        code = location.partition("code=")[2]
        assert f"flock_code={code};" in self.cookies
        exchanged = flock.anonymous().post(f"{AUTH}/exchange", {"code": code})
        assert exchanged.status == 200, exchanged.body
        assert flock.anonymous().post(f"{AUTH}/exchange", {"code": code}).status == 401
        return exchanged.json()


@pytest.fixture
def github(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeGitHub]:
    fake = FakeGitHub()
    monkeypatch.setattr(GitHub, "TOKEN_URL", f"{fake.url}/token")
    monkeypatch.setattr(GitHub, "API_URL", fake.url)
    yield fake
    fake.server.shutdown()
    fake.server.server_close()
    fake.thread.join(timeout=5)
    assert not fake.thread.is_alive()


def test_anyone_joins_without_an_organization(make_flock: Flocks, github: FakeGitHub) -> None:
    server = make_flock(**SETTINGS)
    assert server.anonymous().get("/api/v1/auth/config").json()["github"] is True
    github.person(7, "Mei@x.io")
    session = github.session(server)
    user = session["user"]
    assert (user["email"], user["name"], user["github"]) == ("mei@x.io", "Mei", True)
    assert (user["orgs"], user["is_superadmin"], user["has_password"]) == ([], False, False)
    assert github.exchanges[0]["code_verifier"]  # PKCE
    # Found by id from then on, whatever the email and name are now.
    github.person(7, "moved@x.io", name=None)
    assert github.session(server)["user"]["id"] == user["id"]

    # They see what a visitor does: public projects, where they can comment.
    admin = server.client()
    for project in ("open", "closed"):
        admin.create_run(project, "r1")
    at = "/api/v1/projects/flock"
    assert admin.patch(f"{at}/open", {"visibility": "public"}).status == 200
    mei = server.client(token=session["access_token"])
    thread = {"anchor": {"page": "runs", "element": "runs", "point": None}, "body": "hi"}
    assert mei.post(f"{at}/open/comments", thread).status == 201
    assert mei.post(f"{at}/closed/comments", thread).status == 404
    assert mei.get(f"{at}/closed").status == 404
    assert mei.patch(f"{at}/open", {"description": "x"}).status == 404
    assert mei.get("/api/v1/orgs").json()["orgs"] == []
    assert mei.get("/api/v1/projects").json()["projects"] == []
    assert mei.get("/api/v1/users").status == 403
    assert mei.post("/api/v1/projects", {"entity": "flock", "name": "x"}).status == 404


def test_it_links_accounts_and_accepts_invites(make_flock: Flocks, github: FakeGitHub) -> None:
    server = make_flock(**SETTINGS)
    alice = server.add_user("alice@lab.test")
    github.person(1, "Alice@lab.test")
    assert github.session(server)["user"]["id"] == alice.id
    # Another GitHub account can't take an email that is linked already.
    github.person(2, "alice@lab.test")
    assert github.sign_in(server).startswith(f"{APP_URL}/login?error=forbidden")

    invite = server.client().post("/api/v1/orgs/flock/invites", {"email": "bo@x.io"}).json()
    github.person(3, "eve@x.io")
    refused = github.sign_in(server, invite=invite["token"])
    assert refused.startswith(f"{APP_URL}/login?error=forbidden")
    github.person(4, "bo@x.io")
    orgs = github.session(server, invite=invite["token"])["user"]["orgs"]
    assert [(org["name"], org["role"]) for org in orgs] == [("flock", "member")]


def test_it_never_makes_the_first_account(make_flock: Flocks, github: FakeGitHub) -> None:
    server = make_flock(bootstrap=False, **SETTINGS)
    github.person(1, "eve@x.io")
    assert github.sign_in(server).startswith(f"{APP_URL}/login?error=forbidden")
    assert server.anonymous().get("/api/v1/auth/config").json()["signup_open"] is True


def test_sign_ins_that_fail(make_flock: Flocks, github: FakeGitHub) -> None:
    server = make_flock(**SETTINGS)
    server.add_user("alice@lab.test")

    def error(**kwargs: Any) -> str:
        return parse_qs(urlparse(github.sign_in(server, **kwargs)).query)["error"][0]

    # An address that was only typed in proves nothing.
    github.person(1, "alice@lab.test", verified=False)
    assert error() == "unverified"
    github.person(1, "alice@lab.test")
    assert error(state="forged") == "state"
    assert error(cookie=False) == "expired"
    github.token = {"error": "bad_verification_code"}
    assert error() == "github"
    github.token = {"access_token": "revoked"}
    assert error() == "github"
    users = server.client().get("/api/v1/users").json()["users"]
    assert not any(user["github"] for user in users)


def test_it_is_off_until_configured(make_flock: Flocks) -> None:
    server = make_flock()
    assert server.anonymous().get("/api/v1/auth/config").json()["github"] is False
    assert server.anonymous().get(f"{AUTH}/start").status == 404
    assert server.anonymous().get(f"{AUTH}/callback", code="x", state="y").status == 404
    assert server.anonymous().get("/api/v1/auth/gitlab/start").status == 422
