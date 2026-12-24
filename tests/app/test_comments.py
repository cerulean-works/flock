"""Comments on a project's plots and tables (053): who reads and writes them, what an anchor may
hold, and threads that outlive what they are about."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from app.api.src.core import comments as core

if TYPE_CHECKING:
    from tests.app.conftest import Client, FlockServer, Response

P = "/api/v1/projects/flock"
STEP = {"kind": "step", "run": "r1", "metric": "loss", "step": 10}
SECRET = "the private word"


def anchor(point: Any = None, page: str = "runs", element: str = "panel/loss") -> dict:
    return {"page": page, "element": element, "point": point}


def post(client: Client, point: Any = None, body: str = "why?", **at: str) -> Response:
    return client.post(f"{P}/p/comments", {"anchor": anchor(point, **at), "body": body})


def page(client: Client, key: str = "runs", project: str = "p") -> dict:
    resp = client.get(f"{P}/{project}/comments", page=key)
    assert resp.status == 200, resp.body
    return resp.json()


def publish(api: Client, visibility: str = "public", project: str = "p") -> None:
    assert api.patch(f"{P}/{project}", {"visibility": visibility}).status == 200


class People:
    """Project ``p`` with run ``r1``, and everyone who may come across it."""

    def __init__(self, flock: FlockServer) -> None:
        self.admin = flock.client()
        self.admin.create_run("p", "r1", display_name="first")
        self.admin.stream("p", "r1", history=[{"_step": 0, "loss": 1.0}], complete=0)
        assert self.admin.post("/api/v1/orgs", {"name": "lab"}).status == 201
        self.member = flock.add_user("m@x.io").api
        self.outsider = flock.add_user("o@x.io", org="lab").api
        self.anon = flock.anonymous()


@pytest.fixture
def people(flock: FlockServer) -> People:
    return People(flock)


# ---------------------------------------------------------------------- access


def test_threads_of_a_private_project_are_never_served(people: People) -> None:
    assert post(people.member, STEP, SECRET).status == 201
    thread = page(people.member)["threads"][0]
    comment = thread["comments"][0]["id"]
    at = f"{P}/p/comments"
    for client, status in ((people.outsider, 404), (people.anon, 404)):
        resp = client.get(at, page="runs")
        assert resp.status == status
        # The answer for a project that doesn't exist.
        unknown = client.get(f"{P}/nope/comments", page="runs")
        assert resp.body == unknown.body.replace(b"nope", b"p")
    for client, status in ((people.outsider, 404), (people.anon, 401)):
        assert post(client).status == status
        assert client.post(f"{at}/{thread['id']}", {"body": "x"}).status == status
        assert client.patch(f"{at}/{thread['id']}", {"resolved": True}).status == status
        assert client.delete(f"{at}/{thread['id']}/{comment}").status == status
    assert page(people.member)["threads"] == [thread]


VIEWERS = ("admin", "member", "outsider", "anon")
ACTIONS = st.one_of(
    st.tuples(st.just("visibility"), st.sampled_from(("public", "private")), st.just(0)),
    st.tuples(
        st.sampled_from(("read", "create", "reply", "resolve", "delete")),
        st.sampled_from(VIEWERS),
        st.integers(0, 5),
    ),
)


@settings(
    max_examples=25, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture]
)
@given(actions=st.lists(ACTIONS, min_size=5, max_size=25))
def test_access_holds_whatever_happens(
    people: People, monkeypatch: pytest.MonkeyPatch, actions: list[tuple[str, str, int]]
) -> None:
    """In any order of writes and visibility changes: no thread of a private project answers a
    viewer who can't read it, no write succeeds without an identity, and only authors and admins
    resolve or delete."""
    monkeypatch.setattr(core, "RATES", ())
    publish(people.admin, "private")
    at = f"{P}/p/comments"
    public = False
    for action, who, pick in actions:
        if action == "visibility":
            public = who == "public"
            publish(people.admin, who)
            continue
        client: Client = getattr(people, who)
        readable = public or who in ("admin", "member")
        before = page(people.admin)["threads"]
        thread = before[pick % len(before)] if before else None
        allowed = who == "admin"
        if thread and readable:
            seen = next(t for t in page(client)["threads"] if t["id"] == thread["id"])
            first = seen["comments"][0]
            allowed = seen["can_resolve"] if action == "resolve" else first["can_delete"]
            assert allowed or who != "admin"
            assert not (allowed and who == "anon")
        if action == "read":
            resp = client.get(at, page="runs")
            assert resp.status == (200 if readable else 404)
            assert readable or SECRET.encode() not in resp.body
            continue
        if action == "create":
            resp = post(client, STEP, SECRET)
        elif thread is None:
            continue
        elif action == "reply":
            resp = client.post(f"{at}/{thread['id']}", {"body": SECRET})
        elif action == "resolve":
            resp = client.patch(f"{at}/{thread['id']}", {"resolved": not thread["resolved"]})
        else:
            resp = client.delete(f"{at}/{thread['id']}/{thread['comments'][0]['id']}")
        assert SECRET.encode() not in resp.body
        if who == "anon":
            assert resp.status == 401
        elif not readable:
            assert resp.status == 404
        elif action in ("create", "reply"):
            assert resp.status in (201, 204)
        else:
            assert resp.status == (204 if allowed else 403)
        if resp.status >= 400:
            assert page(people.admin)["threads"] == before


def test_outsiders_comment_on_public_projects(people: People) -> None:
    publish(people.admin)
    assert page(people.anon)["can_write"] is False
    assert page(people.outsider)["can_write"] is True
    assert post(people.anon).status == 401
    assert post(people.outsider, STEP).status == 201
    seen = people.anon.get(f"{P}/p/comments", page="runs")
    assert b"@" not in seen.body  # no email address, of anyone
    (thread,) = seen.json()["threads"]
    assert (thread["can_resolve"], thread["comments"][0]["can_delete"]) == (False, False)
    assert thread["comments"][0]["author"].keys() == {"id", "name", "avatar_url"}
    # Made private again, it is closed to the thread's own author too.
    publish(people.admin, "private")
    assert people.outsider.get(f"{P}/p/comments", page="runs").status == 404
    assert people.outsider.post(f"{P}/p/comments/{thread['id']}", {"body": "x"}).status == 404


def test_a_thread_is_reached_only_through_its_own_project(people: People) -> None:
    publish(people.admin)
    assert post(people.member, STEP, SECRET).status == 201
    thread = page(people.member)["threads"][0]
    comment = thread["comments"][0]["id"]
    # The outsider runs a project of their own, where they'd be an admin.
    assert people.admin.post(
        "/api/v1/projects", {"entity": "lab", "name": "own", "visibility": "public"}
    ).status == 201  # fmt: skip
    other = "/api/v1/projects/lab/own/comments"
    for client in (people.outsider, people.admin):
        assert client.get(other, page="runs").json()["threads"] == []
        assert client.post(f"{other}/{thread['id']}", {"body": "x"}).status == 404
        assert client.patch(f"{other}/{thread['id']}", {"resolved": True}).status == 404
        assert client.delete(f"{other}/{thread['id']}/{comment}").status == 404
    # Nor is a comment through another thread of the same project.
    assert post(people.outsider).status == 201
    mine = page(people.outsider)["threads"][0]["id"]
    assert people.outsider.delete(f"{P}/p/comments/{mine}/{comment}").status == 404
    assert page(people.member)["threads"][1] == thread


def test_only_authors_and_admins_resolve_and_delete(people: People) -> None:
    publish(people.admin)
    assert post(people.outsider, STEP).status == 201
    at = f"{P}/p/comments/{page(people.admin)['threads'][0]['id']}"
    assert people.member.post(at, {"body": "a data shard boundary"}).status == 204
    first, reply = page(people.admin)["threads"][0]["comments"]
    assert people.member.patch(at, {"resolved": True}).status == 403
    assert people.member.delete(f"{at}/{first['id']}").status == 403
    assert people.outsider.delete(f"{at}/{reply['id']}").status == 403
    assert people.outsider.patch(at, {"resolved": True}).status == 204
    assert page(people.anon)["threads"][0]["resolved"] is True
    assert people.admin.patch(at, {"resolved": False}).status == 204
    assert page(people.anon)["threads"][0]["resolved"] is False
    # Deleting its first comment leaves others' replies; the last one takes the thread.
    assert people.outsider.delete(f"{at}/{first['id']}").status == 204
    assert [c["body"] for c in page(people.anon)["threads"][0]["comments"]] == [reply["body"]]
    assert people.admin.delete(f"{at}/{reply['id']}").status == 204
    assert page(people.anon)["threads"] == []
    assert people.admin.post(at, {"body": "x"}).status == 404


def test_wandb_keys_cannot_comment(people: People) -> None:
    key = people.member.post("/api/v1/me/wandb-keys", {"name": "k"}).json()["key"]
    resp = people.anon.request(
        "POST",
        f"{P}/p/comments",
        body={"anchor": anchor(), "body": "x"},
        headers={"x-api-key": key},
    )
    assert resp.status == 401
    assert page(people.member)["threads"] == []


# ---------------------------------------------------------------------- what is kept


@pytest.mark.parametrize(
    "point",
    [
        None,
        STEP,
        {"kind": "range", "axis": "_step", "start": 100, "end": 250.5},
        {"kind": "run", "run": "r1"},
        {"kind": "row", "row": "base_easy / arc"},
    ],
)
def test_anchors_and_bodies_come_back_as_written(people: People, point: Any) -> None:
    body = "<script>alert(1)</script>\n\n**bold** & [x](javascript:alert(1)) 你好"
    assert post(people.member, point, f"  {body}\n", element="panel/train/loss").status == 201
    (thread,) = page(people.member)["threads"]
    assert thread["anchor"] == anchor(point, element="panel/train/loss")
    assert thread["comments"][0]["body"] == body  # text: the dashboard never reads it as markup
    assert thread["run_name"] == ("first" if point and "run" in point else None)
    assert thread["detached"] is False


@pytest.mark.parametrize(
    "bad",
    [
        {"point": {"kind": "xy", "x": 1, "y": 2}},
        {"point": {**STEP, "extra": {"a": 1}}},
        {"point": {**STEP, "step": "NaN"}},
        {"point": {**STEP, "step": float("nan")}},
        {"point": {**STEP, "step": float("inf")}},
        {"point": {**STEP, "metric": "a\ud800"}},
        {"point": {**STEP, "metric": "x" * 513}},
        {"point": {**STEP, "run": {"$ne": None}}},
        {"point": {"kind": "row", "row": "a\x00b"}},
        {"point": [STEP]},
        {"element": ""},
        {"element": "PANEL"},
        {"element": "panel/" + "x" * 600},
        {"element": "panel/a\nb"},
        {"page": "datasets"},
        {"page": "run/a/b"},
        {"page": "group/x"},
        {"page": "runs\n"},
        {"other": 1},
    ],
)
def test_anchors_hold_nothing_else(people: People, bad: dict) -> None:
    # The standard library's: it sends a NaN and half a surrogate pair as they are.
    sent = json.dumps({"anchor": anchor() | bad, "body": "x"}).encode()
    resp = people.member.post(f"{P}/p/comments", sent)
    assert resp.status == 422, resp.body
    assert page(people.member)["threads"] == []


@pytest.mark.parametrize("body", ["", "  \n ", "x" * 10_001, "a\x00b", "\ud800", None, 3])
def test_bodies_are_short_text(people: People, body: Any) -> None:
    sent = json.dumps({"anchor": anchor(), "body": body}).encode()
    assert people.member.post(f"{P}/p/comments", sent).status == 422


def test_ids_out_of_range_are_refused(people: People) -> None:
    assert people.admin.patch(f"{P}/p/comments/{2**63}", {"resolved": True}).status == 422
    assert people.admin.delete(f"{P}/p/comments/1/{2**70}").status == 422
    assert people.admin.patch(f"{P}/p/comments/999", {"resolved": True}).status == 404


def test_threads_need_a_page_and_run_of_the_project(people: People) -> None:
    people.admin.create_run("q", "elsewhere")
    assert post(people.member, {"kind": "run", "run": "elsewhere"}).status == 404
    assert post(people.member, page="run/elsewhere").status == 404
    assert post(people.member, page="group/1").status == 404
    assert post(people.member, page="run/r1").status == 201
    assert len(page(people.member, "run/r1")["threads"]) == 1
    assert page(people.member)["threads"] == []


def test_threads_outlive_their_run_and_page(people: People) -> None:
    group = people.member.post(f"{P}/p/groups", {"name": "g", "runs": ["r1"]}).json()
    assert post(people.member, STEP, "on the line").status == 201
    assert post(people.member, page="run/r1", body="on the run's page").status == 201
    assert post(people.member, page=f"group/{group['id']}", body="on the group").status == 201
    assert [t["detached"] for t in page(people.member)["threads"]] == [False]
    assert people.admin.delete(f"{P}/p/runs/r1").status in (200, 204)
    assert people.admin.delete(f"{P}/p/groups/{group['id']}").status in (200, 204)
    threads = page(people.member)["threads"]
    assert [t["comments"][0]["body"] for t in threads] == [
        "on the group",
        "on the run's page",
        "on the line",
    ]
    assert all(t["detached"] for t in threads)
    assert threads[-1]["run_name"] == "first"
    # A run that takes the deleted one's id is another run.
    people.admin.create_run("p", "r1", display_name="second")
    assert page(people.member)["threads"] == threads
    assert page(people.member, "run/r1")["threads"] == []


def test_comments_stay_when_their_author_goes(flock: FlockServer, people: People) -> None:
    gone = flock.add_user("gone@x.io")
    assert post(gone.api).status == 201
    assert people.admin.delete(f"/api/v1/users/{gone.id}").status == 204
    (thread,) = page(people.member)["threads"]
    assert (thread["comments"][0]["author"], thread["can_resolve"]) == (None, False)


def test_an_account_can_only_write_so_much(people: People, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(core, "RATES", ((60, 3, 1),))
    publish(people.admin, "public")
    for _ in range(2):
        assert post(people.member).status == 201
    thread = page(people.member)["threads"][0]["id"]
    assert people.member.post(f"{P}/p/comments/{thread}", {"body": "x"}).status == 204
    assert post(people.member).status == 429
    assert people.member.post(f"{P}/p/comments/{thread}", {"body": "x"}).status == 429
    assert post(people.admin).status == 201  # each account has its own
    comment = page(people.member)["threads"][-1]["comments"][0]["id"]
    first = page(people.member)["threads"][-1]["id"]
    assert people.member.delete(f"{P}/p/comments/{first}/{comment}").status == 204
    assert post(people.member).status == 429  # deleting gives nothing back
    assert [post(people.outsider).status for _ in range(2)] == [201, 429]


def test_open_threads_come_before_resolved_ones(people: People) -> None:
    for body in ("open", "done"):
        assert post(people.member, body=body).status == 201
    done = page(people.member)["threads"][0]["id"]
    assert people.member.patch(f"{P}/p/comments/{done}", {"resolved": True}).status == 204
    assert [t["comments"][0]["body"] for t in page(people.member)["threads"]] == ["open", "done"]


def test_changes_are_logged_without_what_they_say(
    people: People, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level("INFO")
    assert post(people.member, body="the secret plan").status == 201
    [thread] = page(people.member)["threads"]
    at = f"{P}/p/comments/{thread['id']}"
    assert people.member.patch(at, {"resolved": True}).status == 204
    assert people.member.delete(f"{at}/{thread['comments'][0]['id']}").status == 204
    lines = {r.getMessage(): getattr(r, "fields", {}) for r in caplog.records}
    for message in ("comment thread started", "comment thread state changed", "comment deleted"):
        assert lines[message]["thread"] == thread["id"]
        assert lines[message]["user"]
    assert "secret plan" not in caplog.text


def test_names_may_hold_any_text(people: People) -> None:
    name = "訓練\u3000損失\u00a0é"
    assert post(people.member, STEP | {"metric": name}, element=f"panel/{name}").status == 201


def test_threads_have_a_size(people: People, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(core, "MAX_COMMENTS", 2)
    assert post(people.member).status == 201
    at = f"{P}/p/comments/{page(people.member)['threads'][0]['id']}"
    assert people.member.post(at, {"body": "x"}).status == 204
    assert people.member.post(at, {"body": "x"}).status == 409


def test_admins_choose_where_issues_open(people: People) -> None:
    assert page(people.member)["issue_repo"] is None
    at = f"{P}/p"
    assert people.member.patch(at, {"issue_repo": "o/r"}).status == 403
    for bad in ("o", "o/r/x", "https://evil.test/o/r", "o/..", "o/r?title=x", "-o/r", "o/r#"):
        assert people.admin.patch(at, {"issue_repo": bad}).status == 422, bad
    saved = people.admin.patch(at, {"issue_repo": "https://github.com/cerulean-works/flock/"})
    assert saved.json()["issue_repo"] == "cerulean-works/flock"
    assert page(people.member)["issue_repo"] == "cerulean-works/flock"
    assert people.admin.patch(at, {"description": "d"}).json()["issue_repo"] is not None
    assert people.admin.patch(at, {"issue_repo": None}).json()["issue_repo"] is None
