"""Creating the S3 service's role and database (047, D304)."""

from __future__ import annotations

import asyncio
import itertools
import os
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

import asyncpg
import pytest

from app.api.src.db.s3_database import ensure_s3_database
from tests.app.conftest import make_store

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path

    from tests.app.conftest import Postgres

_names = itertools.count()


def execute(url: str, *statements: str) -> None:
    async def run() -> None:
        conn = await asyncpg.connect(url)
        try:
            for statement in statements:
                await conn.execute(statement)
        finally:
            await conn.close()

    asyncio.run(run())


def fetchval(url: str, query: str, *args: Any) -> Any:
    async def run() -> Any:
        conn = await asyncpg.connect(url)
        try:
            return await conn.fetchval(query, *args)
        finally:
            await conn.close()

    return asyncio.run(run())


@pytest.fixture
def new_name(postgres: Postgres) -> Iterator[Callable[[], str]]:
    """Names for roles and databases of the test's own: every test shares the server."""
    names: list[str] = []

    def make() -> str:
        names.append(f"s3_test_{os.getpid()}_{next(_names)}")
        return names[-1]

    yield make
    for name in reversed(names):  # a database goes before the role that owns it
        execute(postgres.admin_url, f"DROP DATABASE IF EXISTS {name} WITH (FORCE)")
    for name in reversed(names):
        there = fetchval(postgres.admin_url, "SELECT 1 FROM pg_roles WHERE rolname = $1", name)
        if there:
            execute(
                postgres.admin_url,
                f"REASSIGN OWNED BY {name} TO CURRENT_USER",  # a flock's database, which goes later
                f"DROP OWNED BY {name}",
                f"DROP ROLE {name}",
            )


def url_as(postgres: Postgres, role: str, password: str, database: str) -> str:
    host = postgres.admin_url.rpartition("@")[2].partition("/")[0]
    return f"postgresql://{role}:{quote(password)}@{host}/{database}"


def test_the_role_and_database_are_made_once_and_kept_apart(
    postgres: Postgres, new_name: Callable[[], str], caplog: pytest.LogCaptureFixture
) -> None:
    name, flock = new_name(), postgres.create(migrated=False)
    caplog.set_level("DEBUG")
    password = "it's a \\ paßword%"
    assert asyncio.run(ensure_s3_database(flock, password, name))
    own = url_as(postgres, name, password, name)
    execute(own, "CREATE TABLE kept (x int)", "INSERT INTO kept VALUES (1)")
    role = "SELECT rolsuper OR rolcreatedb OR rolcreaterole FROM pg_roles WHERE rolname = $1"
    assert fetchval(postgres.admin_url, role, name) is False
    # Not into Flock's database, which Flock's own user still reaches.
    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        execute(url_as(postgres, name, password, flock.rpartition("/")[2]), "SELECT 1")
    assert fetchval(flock, "SELECT 1") == 1

    # Again, with a new password: the old one stops working and nothing else changes.
    assert asyncio.run(ensure_s3_database(flock, "second", name))
    assert fetchval(url_as(postgres, name, "second", name), "SELECT x FROM kept") == 1
    with pytest.raises(asyncpg.InvalidPasswordError):
        execute(own, "SELECT 1")
    assert password not in caplog.text and "second" not in caplog.text


def test_replicas_make_it_at_once(postgres: Postgres, new_name: Callable[[], str]) -> None:
    name, flock = new_name(), postgres.create(migrated=False)

    async def together() -> list[bool]:
        return await asyncio.gather(*(ensure_s3_database(flock, "pw", name) for _ in range(6)))

    assert asyncio.run(together()) == [True] * 6
    assert fetchval(url_as(postgres, name, "pw", name), "SELECT current_user") == name


def test_a_user_without_the_right_to_is_told(
    postgres: Postgres, new_name: Callable[[], str], caplog: pytest.LogCaptureFixture
) -> None:
    owner, name, other = new_name(), new_name(), new_name()
    execute(
        postgres.admin_url,
        f"CREATE ROLE {owner} LOGIN PASSWORD 'pw'",
        f"CREATE ROLE {other} LOGIN PASSWORD 'pw'",
    )
    database = postgres.create(migrated=False).rpartition("/")[2]
    flock = url_as(postgres, owner, "pw", database)
    assert asyncio.run(ensure_s3_database(flock, "secret-pw", name)) is False
    assert "CREATEROLE and CREATEDB" in caplog.text and "secret-pw" not in caplog.text
    # The lock is free again, and with the rights it works, for a user that's no superuser.
    execute(postgres.admin_url, f"ALTER ROLE {owner} CREATEROLE CREATEDB")
    # But for keeping it out of Flock's database, which takes its owner.
    assert asyncio.run(ensure_s3_database(flock, "secret-pw", name)) is False
    assert "can still connect to Flock's database" in caplog.text
    assert fetchval(url_as(postgres, name, "secret-pw", name), "SELECT 1") == 1
    execute(postgres.admin_url, f"ALTER DATABASE {database} OWNER TO {owner}")
    assert asyncio.run(ensure_s3_database(flock, "secret-pw", name))
    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        execute(url_as(postgres, name, "secret-pw", database), "SELECT 1")
    # Others who could connect still can.
    assert fetchval(url_as(postgres, other, "pw", database), "SELECT 1") == 1


def test_an_unreachable_server_is_logged(caplog: pytest.LogCaptureFixture) -> None:
    url = "postgresql://flock:hidden@127.0.0.1:1/flock"
    assert asyncio.run(ensure_s3_database(url, "secret-pw")) is False
    assert "couldn't connect" in caplog.text
    assert "hidden" not in caplog.text and "secret-pw" not in caplog.text


@pytest.mark.parametrize("password", [None, "pw"])
def test_flock_makes_it_at_startup_if_given_the_password(
    postgres: Postgres, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, password: str | None
) -> None:
    asked: list[tuple[str, str]] = []

    async def ensure(dsn: str, given: str) -> bool:
        asked.append((dsn, given))
        return False  # which Flock starts without

    monkeypatch.setattr("app.api.src.core.store.ensure_s3_database", ensure)
    url = postgres.create()

    async def start() -> None:
        store = make_store(url, tmp_path, s3_db_password=password)
        await store.open()
        await store.close()

    asyncio.run(start())
    assert asked == ([(url, "pw")] if password else [])
