"""What must hold of every name, page, credential and setting the hub's client handles, not only of
the ones the other tests name. A failure prints the smallest input that breaks the property."""

import json
import math
import tempfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from urllib.parse import unquote

import h11
import httpx
import pytest
from click import BadParameter
from click.testing import CliRunner
from hypothesis import assume, example, given
from hypothesis import strategies as st

from flock.cli import api, credentials
from flock.cli.main import main
from flock.hub import datasets, models, s3
from flock.hub._scope import split_project
from flock.hub.cli import _scoped, parse_duration, set_profile
from flock.hub.datasets import DataFile, Manifest
from flock.hub.datasets.cli import _amount
from flock.hub.models._common import Ref
from flock.hub.s3 import client

# Characters that mean something in a ref, a URL or a config file, among plain ones.
names = st.text(st.sampled_from("ab1-_. :@/?#%é\\"), max_size=9)
pieces = st.text(st.sampled_from("ab1-_. ?#%é"), min_size=1, max_size=9)


class Hub:
    """Flock's API as `answer` gives it, over httpx's mock transport. Keeps every request."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.answer: Any = {}

    def __call__(self, request: httpx.Request) -> httpx.Response:
        # httpx's mock transport takes any header, so the check its real one makes is made here.
        try:
            h11.Request(method=request.method, target="/", headers=request.headers.raw)
        except h11.LocalProtocolError as error:
            raise httpx.LocalProtocolError(str(error)) from None
        self.requests.append(request)
        body = self.answer(request) if callable(self.answer) else self.answer
        return httpx.Response(204 if request.method == "DELETE" else 200, json=body)

    @property
    def path(self) -> str:
        """The last request's path as it was sent."""
        return self.requests[-1].url.raw_path.decode()


@pytest.fixture(scope="module")
def hub() -> Iterator[Hub]:
    hub = Hub()
    with pytest.MonkeyPatch.context() as patch, tempfile.TemporaryDirectory() as config:
        patch.setenv("FLOCK_CONFIG_DIR", config)
        patch.setenv("FLOCK_HOST", "https://flock.test")
        patch.setenv("FLOCK_TOKEN", "token")
        transport = httpx.MockTransport(hub)

        def mocked(_pid: int, host: str, token: str) -> httpx.Client:
            headers = {"Authorization": f"Bearer {token}"}
            return httpx.Client(base_url=host, headers=headers, transport=transport)

        patch.setattr(client, "_client", mocked)
        patch.setattr(api, "TRANSPORT", transport)
        yield hub


# ---------------------------------------------------------------------- names


@given(names)
def test_a_ref_prints_as_text_that_parses_to_it(text: str) -> None:
    try:
        ref = Ref.parse(text, default_org=lambda: "org")
    except ValueError:
        return
    assert Ref.parse(str(ref), default_org=lambda: "org") == ref


@given(names, st.none() | pieces)
def test_a_command_hands_on_the_ref_it_parsed(text: str, project: str | None) -> None:
    try:
        ref = Ref.parse(text, project=project, default_org=lambda: "org")
    except ValueError:
        return
    again, scope = _scoped(ref)
    assert Ref.parse(again, **scope) == ref


@given(pieces, pieces)
def test_org_slash_project_is_the_project_beside_its_org(project: str, org: str) -> None:
    assert split_project(f"{org}/{project}") == (org, project) == split_project(project, org)


@given(pieces)
@example("data?old")  # sent as the bucket `data`
def test_a_bucket_s_route_names_that_bucket(hub: Hub, name: str) -> None:
    if name in (".", ".."):
        with pytest.raises(s3.S3Error):
            s3.delete_bucket(name, "acme")
        return
    s3.delete_bucket(name, "acme")
    before, _, last = hub.path.rpartition("/")
    assert before == "/api/v1/orgs/acme/buckets" and unquote(last) == name


@given(pieces, pieces)
@example("m", "..")  # sent as the model's own route
@example("m", "v1#x")  # sent as the tag `v1`
def test_a_tag_s_route_names_that_model_and_tag(hub: Hub, model: str, tag: str) -> None:
    if {model, tag} & {".", ".."}:
        with pytest.raises((s3.S3Error, ValueError)):
            models.untag(f"acme/{model}", tag)
        return
    models.untag(f"acme/{model}", tag)
    sent = [unquote(part) for part in hub.path.split("/")]
    assert sent == ["", "api", "v1", "orgs", "acme", "models", model, "-", "tags", tag]


@given(st.lists(st.sampled_from(["a", "acme", "b-1"]), max_size=3), st.none() | st.just("p"))
def test_models_list_asks_for_the_folder_it_was_given(
    hub: Hub, folders: list[str], project: str | None
) -> None:
    hub.answer = {"kind": "folder", "models": [], "folders": [], "cursor": None}
    folder = "/".join(folders)
    given_as = f"p:{folder}" if project else "/".join(["acme", *folders])
    result = CliRunner().invoke(main, ["models", "list", given_as, "--org", "acme"])
    assert result.exit_code == 0, result.exception
    asked = hub.requests[-1].url
    assert asked.path == "/api/v1/orgs/acme/models"
    assert asked.params["folder"] == folder and asked.params.get("project") == project


# ---------------------------------------------------------------------- pages


@given(st.lists(st.integers(0, 4), min_size=1, max_size=6))
def test_every_page_s_items_are_listed_once_in_order(hub: Hub, sizes: list[int]) -> None:
    """Whatever the size of each page, an empty one included."""
    total = sum(sizes)
    starts = [sum(sizes[:i]) for i in range(len(sizes))]

    def page(request: httpx.Request) -> dict[str, Any]:
        query = request.url.params
        index = int(query.get("cursor") or query.get("before") or 0)
        found = range(starts[index], starts[index] + sizes[index])
        cursor = str(index + 1) if index + 1 < len(sizes) else None
        items = [{"model": "acme/m", "number": n, "digest": "", "path": str(n)} for n in found]
        shape = {"kind": "folder", "folders": items, "files": [], "cursor": cursor}
        return {**shape, "datasets": items, "models": items, "versions": items}

    hub.answer = page
    assert [v.number for v in models.versions("acme/m")] == list(range(total))
    for listed, key in (
        (models.list_models("acme"), "models"),
        (datasets.list_datasets(org="acme"), "datasets"),
    ):
        assert [item["number"] for item in listed[key]] == list(range(total))
        assert [item["number"] for item in listed["folders"]] == list(range(total))


# ---------------------------------------------------------------------- credentials


@given(st.text(max_size=3), st.text(max_size=3))
@example("", "\n")  # a secret read from a file: httpx's error printed the header
@example("\r", "é")
def test_no_error_or_output_holds_the_token(hub: Hub, before: str, after: str) -> None:
    assume("\0" not in before + after)  # the environment can't hold it
    secret = "sEcReT"
    hub.answer = {"error": "no"}
    try:
        env = {"FLOCK_TOKEN": f"{before}{secret}{after}"}
        for command in (["whoami"], ["s3", "buckets", "list", "--org", "acme"]):
            result = CliRunner().invoke(main, command, env=env)
            assert secret not in result.output + str(result.exception)
        with pytest.MonkeyPatch.context() as patch:
            patch.setenv("FLOCK_TOKEN", env["FLOCK_TOKEN"])
            found = credentials.resolve()
            assert found is not None and found.source == "env" and secret not in repr(found)
    except UnicodeEncodeError:
        assume(False)  # a lone surrogate, which the environment can't hold either
    except ValueError as error:
        assert secret not in str(error)


anything = st.recursive(
    st.none() | st.booleans() | st.integers() | st.text(max_size=3),
    lambda inner: st.lists(inner, max_size=2) | st.dictionaries(st.text(max_size=3), inner),
)


@given(anything | st.fixed_dictionaries({}, optional={"host": anything, "token": anything}))
@example({"host": "https://flock.test", "token": 12345})
def test_any_saved_file_is_a_sign_in_or_none(content: object) -> None:
    with pytest.MonkeyPatch.context() as patch, tempfile.TemporaryDirectory() as config:
        patch.setenv("FLOCK_CONFIG_DIR", config)
        credentials.credentials_path().write_text(json.dumps(content))
        saved = credentials.load()
    assert saved is None or (saved["host"] and saved["token"].isprintable())


@given(st.text(st.sampled_from(" \n\t\r")))
def test_a_blank_token_isnt_replaced_by_another_sign_in(blank: str) -> None:
    with pytest.MonkeyPatch.context() as patch, tempfile.TemporaryDirectory() as config:
        patch.setenv("FLOCK_CONFIG_DIR", config)
        credentials.save("https://flock.test", "saved", {})
        with pytest.raises(ValueError, match="empty"):
            credentials.resolve(token=blank)
        if blank:
            patch.setenv("FLOCK_TOKEN", blank)
            with pytest.raises(ValueError, match="empty"):
                credentials.resolve()


@given(st.sampled_from(["", " ", "\n", "\x01", "é"]), st.sampled_from(["", " ", "\n"]))
def test_a_damaged_sign_in_is_cleaned_or_counts_as_none(inside: str, after: str) -> None:
    with pytest.MonkeyPatch.context() as patch, tempfile.TemporaryDirectory() as config:
        patch.setenv("FLOCK_CONFIG_DIR", config)
        credentials.save("https://flock.test", f"a{inside}b{after}", {})
        saved = credentials.load()
    if inside in ("", " "):
        assert saved is not None and saved["token"] == f"a{inside}b"
    else:
        assert saved is None


# ---------------------------------------------------------------------- settings and amounts

HEADER = "[profile flock]"
config_lines = st.lists(
    st.sampled_from([HEADER, " [profile flock] ", "[profile b]", "[default]", "region = x", ""]),
    max_size=9,
)


def other_sections(text: str) -> list[str]:
    kept, own = [], False
    for line in text.splitlines():
        if line.strip().startswith("["):
            own = line.strip() == HEADER
        if not own and line.strip():
            kept.append(line)
    return kept


@given(config_lines)
@example([HEADER, "region = a", HEADER, "region = b"])  # the second one stayed, and won
def test_a_profile_is_written_once_and_the_others_are_kept(lines: list[str]) -> None:
    text = "\n".join(lines)
    written, replaced = set_profile(text, HEADER, ["region = new"])
    assert [line.strip() for line in written.splitlines()].count(HEADER) == 1
    assert written.count("region = new") == 1
    assert other_sections(written) == other_sections(text)
    assert replaced == (HEADER in (line.strip() for line in lines))
    assert set_profile(written, HEADER, ["region = new"]) == (written, True)


@given(st.text(st.sampled_from("0159.%_-enaif \u0661"), max_size=6))
@example("nan%")
@example("inf%")
def test_an_amount_is_positive_and_finite_or_refused(text: str) -> None:
    try:
        amount = _amount(text)
    except BadParameter:
        return
    assert 0 < amount < math.inf


@given(st.text(max_size=12) | st.from_regex(r"\d+(\.\d+)? ?[smhd]?", fullmatch=True))
def test_a_duration_is_positive_and_finite_or_refused(text: str) -> None:
    try:
        seconds = parse_duration(text)
    except BadParameter:
        return
    assert 0 < seconds < math.inf


files = st.lists(st.builds(DataFile, st.text(max_size=5), st.sampled_from(["parquet", "csv"])))
splits = st.dictionaries(st.text(max_size=3), st.dictionaries(st.text(max_size=3), files))


@given(splits, st.none() | st.text(max_size=5))
def test_a_manifest_reads_back_as_written(
    tmp_path_factory: pytest.TempPathFactory, found: dict[str, Any], card: str | None
) -> None:
    manifest = Manifest("a/b", "0" * 40, list(found), found, card)
    folder: Path = tmp_path_factory.mktemp("manifest")
    (folder / datasets.MANIFEST).write_text(manifest.to_json())
    assert Manifest.read(folder) == manifest
