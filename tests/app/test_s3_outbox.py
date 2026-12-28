"""Which changes the triggers of ``s3_outbox`` report (047, D308), on a database no Flock runs
on, so its rows stay. Plain SQL, as any release writes it."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any

import asyncpg
import pytest

if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence

    from tests.app.conftest import Postgres

ORG, OTHER = 1, 2
MEMBER, ADMIN = 1, 2  # ADMIN is a super admin, and a member of no org


class Database:
    def __init__(self, url: str) -> None:
        self.runner = asyncio.Runner()
        self.conn: asyncpg.Connection = self.runner.run(asyncpg.connect(url))

    def run(self, *statements: str) -> None:
        """In one transaction."""

        async def go() -> None:
            async with self.conn.transaction():
                for statement in statements:
                    await self.conn.execute(statement)

        self.runner.run(go())

    def value(self, query: str) -> Any:
        return self.runner.run(self.conn.fetchval(query))

    def changes(self, *statements: str) -> list[int | str]:
        """What running ``statements`` in a transaction adds: orgs' pks and access key ids."""
        self.run("DELETE FROM s3_outbox")
        self.run(*statements)
        rows = self.runner.run(self.conn.fetch("SELECT org_pk, access_key_id FROM s3_outbox"))
        return sorted((akid or org for org, akid in rows), key=str)

    def close(self) -> None:
        self.runner.run(self.conn.close())
        self.runner.close()


def add_key(akid: str, user: int = MEMBER, org: int = ORG, session: int | str = "NULL") -> str:
    return (
        "INSERT INTO s3_keys (access_key_id, user_pk, org_pk, name, read_only, created_at, "
        f"session_pk) VALUES ('{akid}', {user}, {org}, 'k', false, now(), {session})"
    )


SETUP = (
    (
        "INSERT INTO orgs (name, display_name, created_at, updated_at) "
        "VALUES ('flock', 'Flock', now(), now()), ('lab', 'Lab', now(), now())"
    ),
    (
        "INSERT INTO users (email, name, is_superadmin, created_at) VALUES "
        "('member@lab.test', 'Member', false, now()), ('admin@lab.test', 'Admin', true, now())"
    ),
    "INSERT INTO memberships (user_pk, org_pk, role, created_at) VALUES (1, 1, 'member', now())",
    (
        "INSERT INTO sessions (user_pk, refresh_hash, created_at, expires_at) "
        "VALUES (1, 'a', now(), now() + interval '1 day')"
    ),
    "INSERT INTO projects (org_pk, name, created_at, updated_at) VALUES (1, 'p', now(), now())",
    (
        "INSERT INTO s3_buckets (org_pk, name, upstream_name, created_at) "
        "VALUES (1, 'data', '00001-data', now())"
    ),
    "INSERT INTO models (org_pk, name, prefix, created_at) VALUES (1, 'm', 'm', now())",
    (
        "INSERT INTO model_uploads (ulid, model_pk, user_pk, state, files, created_at, "
        "last_activity_at) VALUES ('OPEN', 1, 1, 'open', '[]', now(), now()), "
        "('DONE', 1, 1, 'committed', '[]', now(), now())"
    ),
    add_key("LONG"),
    add_key("EPHEMERAL", session=1),
)


@pytest.fixture
def db(postgres: Postgres) -> Iterator[Database]:
    database = Database(postgres.create())
    database.run(*SETUP)
    yield database
    database.close()


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE s3_keys SET last_used_at = now()",
        "DELETE FROM s3_keys WHERE expires_at <= now()",
        "UPDATE orgs SET updated_at = now(), display_name = 'New'",
        "UPDATE orgs SET s3_key_max_ttl = s3_key_max_ttl, s3_ephemeral_ttl = 3600",
        "UPDATE memberships SET role = 'admin'",
        "DELETE FROM memberships WHERE org_pk = 2",
        "UPDATE users SET name = 'x', is_superadmin = is_superadmin",
        "UPDATE projects SET name = 'q', description = 'd'",
        "UPDATE s3_buckets SET name = name, managed = managed",
        "UPDATE model_uploads SET last_activity_at = now(), state = state",
        "UPDATE model_uploads SET state = 'aborted' WHERE ulid = 'DONE'",
        "UPDATE models SET name = 'n'",
        "DELETE FROM model_uploads WHERE ulid = 'DONE'",
        (
            "INSERT INTO sessions (user_pk, refresh_hash, created_at, expires_at) "
            "VALUES (1, 'b', now(), now())"
        ),
    ],
)
def test_what_does_not_matter_adds_nothing(db: Database, statement: str) -> None:
    assert db.changes(statement) == []


@pytest.mark.parametrize(
    ("statement", "expected"),
    [
        (add_key("NEW"), ["NEW"]),
        ("DELETE FROM s3_keys WHERE access_key_id = 'LONG'", ["LONG"]),
        ("DELETE FROM s3_keys", ["EPHEMERAL", "LONG"]),
        # A super admin counts as the org's only while they have a key in it.
        (add_key("NEW", ADMIN, OTHER), [OTHER, "NEW"]),
        # Cascades.
        ("DELETE FROM sessions", ["EPHEMERAL"]),
        ("DELETE FROM users WHERE pk = 1", [ORG, "EPHEMERAL", "LONG"]),
        (  # as the purge does: its buckets are deleted already
            "UPDATE s3_buckets SET deleted_at = now(); DELETE FROM orgs WHERE pk = 1",
            [ORG, "EPHEMERAL", "LONG"],
        ),
        # The org itself.
        ("UPDATE orgs SET s3_key_max_ttl = 86400 WHERE pk = 1", [ORG]),
        ("UPDATE orgs SET s3_key_max_ttl = NULL WHERE pk = 1", [ORG]),
        ("UPDATE orgs SET deleted_at = now() WHERE pk = 1", [ORG]),
        (
            (
                "INSERT INTO orgs (name, display_name, created_at, updated_at) "
                "VALUES ('new', 'New', now(), now())"
            ),
            [3],
        ),
        ("DELETE FROM memberships", [ORG]),
        (
            (
                "INSERT INTO memberships (user_pk, org_pk, role, created_at) "
                "VALUES (1, 2, 'member', now())"
            ),
            [OTHER],
        ),
        ("UPDATE users SET is_superadmin = true WHERE pk = 1", [ORG]),  # with keys in ORG
        ("UPDATE users SET is_superadmin = false WHERE pk = 2", []),  # without any
        # Buckets.
        (
            (
                "INSERT INTO s3_buckets (org_pk, name, upstream_name, created_at) "
                "VALUES (2, 'data', '00002-data', now())"
            ),
            [OTHER],
        ),
        ("UPDATE s3_buckets SET deleted_at = now()", [ORG]),
        ("UPDATE s3_buckets SET managed = 'datasets'", [ORG]),
        ("DELETE FROM s3_buckets", [ORG]),
        # Folders that can be written to.
        (
            (
                "INSERT INTO projects (org_pk, name, created_at, updated_at) "
                "SELECT 1, 'p' || n, now(), now() FROM generate_series(1, 50) n"
            ),
            [ORG],
        ),
        ("UPDATE projects SET deleted_at = now()", [ORG]),
        ("DELETE FROM projects", [ORG]),
        (
            (
                "INSERT INTO model_uploads (ulid, model_pk, user_pk, state, files, created_at, "
                "last_activity_at) VALUES ('NEW', 1, 1, 'open', '[]', now(), now())"
            ),
            [ORG],
        ),
        ("UPDATE model_uploads SET state = 'committed'", [ORG]),
        ("DELETE FROM model_uploads WHERE ulid = 'OPEN'", [ORG]),
        ("UPDATE models SET deleted_at = now()", [ORG]),
        ("UPDATE models SET prefix = 'other'", [ORG]),
        ("DELETE FROM models", [ORG]),
    ],
)
def test_what_matters_is_reported(
    db: Database, statement: str, expected: Sequence[int | str]
) -> None:
    assert db.changes(statement) == sorted(expected, key=str)


def test_an_api_key_takes_its_keys_along(db: Database) -> None:
    db.run(
        "INSERT INTO api_keys (user_pk, name, prefix, hash, created_at) "
        "VALUES (1, 'ci', 'x', 'x', now())",
        "UPDATE s3_keys SET api_key_pk = 1 WHERE access_key_id = 'LONG'",
    )
    assert db.changes("DELETE FROM api_keys") == ["LONG"]


def test_an_org_is_reported_once_per_transaction(db: Database) -> None:
    changes = [
        "UPDATE orgs SET s3_key_max_ttl = 86400 WHERE pk = 1",
        "DELETE FROM memberships",
        "UPDATE projects SET deleted_at = now()",
        "UPDATE s3_buckets SET deleted_at = now()",
    ]
    assert db.changes(*changes) == [ORG]
    # A later transaction adds its own row: the first may be on its way already.
    db.run("UPDATE orgs SET s3_key_max_ttl = 90000 WHERE pk = 1")
    assert db.value("SELECT count(*) FROM s3_outbox WHERE org_pk = 1") == 2


def test_nothing_is_reported_of_what_rolled_back(db: Database) -> None:
    db.run("DELETE FROM s3_outbox")
    with pytest.raises(asyncpg.DivisionByZeroError):
        db.run("DELETE FROM s3_keys", "SELECT 1 / 0")
    assert db.value("SELECT count(*) FROM s3_outbox") == 0


def test_many_rows_cost_one_notification(db: Database) -> None:
    heard: list[object] = []
    db.runner.run(db.conn.add_listener("s3_outbox", lambda *_: heard.append(1)))
    many = (
        "INSERT INTO s3_keys (access_key_id, user_pk, org_pk, name, read_only, created_at) "
        "SELECT 'BULK' || n, 1, 1, 'k', false, now() FROM generate_series(1, 5000) n"
    )
    assert len(db.changes(many)) == 5000
    assert len(db.changes("DELETE FROM s3_keys WHERE access_key_id LIKE 'BULK%'")) == 5000
    db.value("SELECT 1")
    assert len(heard) == 2
