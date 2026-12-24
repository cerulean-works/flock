from __future__ import annotations

import asyncio
import json
import math
import re
import shutil
from typing import TYPE_CHECKING

import asyncpg
import pytest

from app.api.src.core.history import Series
from app.api.src.db import backfill as backfill_module
from app.api.src.db.database import SchemaError
from app.api.src.db.migrate import Migrations
from app.api.src.settings import Settings
from tests.app.conftest import make_store

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Any

    from tests.app.conftest import Flocks, FlockServer


def test_migration_files_are_numbered_in_sequence() -> None:
    names = [path.name for path in Migrations().files()]
    assert names, "no migrations found"
    assert all(re.fullmatch(r"\d{4}_[a-z0-9_]+(\.contract)?\.sql", name) for name in names), names
    numbers = [int(name[:4]) for name in names]
    assert numbers == list(range(1, len(names) + 1))


def test_migrate_applies_everything_once(postgres: Any) -> None:
    url = postgres.create(migrated=False)
    migrations = Migrations()
    expected = [
        migration.version for migration in migrations.migrations() if not migration.contract
    ]
    assert asyncio.run(migrations.apply(url)) == expected
    assert asyncio.run(migrations.apply(url)) == []

    async def recorded() -> list[str]:
        conn = await asyncpg.connect(url)
        try:
            rows = await conn.fetch("SELECT version FROM schema_migrations ORDER BY 1")
            return [r[0] for r in rows]
        finally:
            await conn.close()

    assert asyncio.run(recorded()) == expected


def test_server_migrates_on_startup(postgres: Any, make_flock: Flocks) -> None:
    url = postgres.create(migrated=False)
    api = make_flock(database_url=url).client()  # the default: migrate_on_startup=True
    api.create_run("p", "r1")
    assert api.only_run("p")["state"] == "running"


def test_server_refuses_unmigrated_database_when_told_not_to_migrate(
    postgres: Any, tmp_path: Path
) -> None:
    store = make_store(postgres.create(migrated=False), migrate_on_startup=False)
    with pytest.raises(SchemaError, match="FLOCK_MIGRATE_ON_STARTUP"):
        asyncio.run(store.open())


@pytest.mark.parametrize(("raw", "expected"), [("false", False), ("0", False), ("TRUE", True)])
def test_boolean_settings_parse_words(raw: str, expected: bool) -> None:
    environ = {"FLOCK_MIGRATE_ON_STARTUP": raw}
    assert Settings.load(environ=environ).migrate_on_startup is expected


def test_servers_share_a_database(flock: FlockServer, tmp_path: Path) -> None:
    """Any number of servers use one database (D83): there is no server lock any more."""

    async def second() -> list[str]:
        store = make_store(flock.database_url)
        await store.open()
        try:
            return [org.name for org in await store.orgs()]
        finally:
            await store.close()

    assert asyncio.run(second()) == ["flock"]


def test_0002_upgrades_existing_data(postgres: Any, make_flock: Flocks, tmp_path: Path) -> None:
    """A database written before system metrics existed keeps its history and gains them."""
    url = postgres.create(migrated=False)
    before = tmp_path / "before"
    before.mkdir()
    shutil.copy(Migrations().directory / "0001_initial.sql", before)
    assert asyncio.run(Migrations(before).apply(url)) == ["0001_initial"]

    # What the previous server wrote: a finished run, its history compacted, its system
    # samples only as raw lines.
    loss = Series()
    loss.extend([0, 1], [1.0, 0.5])
    step = Series()
    step.extend([0, 1], [0.0, 1.0])
    samples = [{"_runtime": 1.0 + i, "system.cpu": 10.0 * i} for i in range(3)]

    async def seed() -> None:
        conn = await asyncpg.connect(url)
        try:
            pk = await conn.fetchval(
                "INSERT INTO runs (entity, project, name, state, created_at, updated_at, "
                "heartbeat_at, history_line_count, events_line_count, compacted_line_count) "
                "VALUES ('flock', 'p', 'r1', 'finished', now(), now(), now(), 2, 3, 2) "
                "RETURNING pk"
            )
            await conn.executemany(
                "INSERT INTO history (run_pk, line, data) VALUES ($1, $2, $3)",
                [(pk, i, json.dumps({"_step": i, "loss": [1.0, 0.5][i]})) for i in range(2)],
            )
            await conn.executemany(
                "INSERT INTO history_columns (run_pk, key, n, data) VALUES ($1, $2, 2, $3)",
                [(pk, "loss", loss.encode()), (pk, "_step", step.encode())],
            )
            await conn.executemany(
                "INSERT INTO events (run_pk, line, data) VALUES ($1, $2, $3)",
                [(pk, i, json.dumps(sample)) for i, sample in enumerate(samples)],
            )
        finally:
            await conn.close()

    asyncio.run(seed())
    assert asyncio.run(Migrations().apply(url)) == [
        "0002_system_metrics",
        "0003_projects",
        "0004_orgs_and_users",
        "0005_gpus_and_budgets",
        "0006_avatars",
        "0007_org_imports",
        "0008_org_display_names",
        "0009_budget_management",
        "0010_cli_sessions",
        "0011_s3",
        "0012_reserve_storage",
        "0013_postgres_only",
        "0014_datasets",
        "0015_models",
        "0016_public_projects",
        "0017_project_creators",
        "0018_hf_imports",
        "0019_bulk_select",
        "0020_instances",
        "0021_dataset_grants",
        "0022_dataset_forks",
        "0023_project_scopes",
        "0025_eval_links",
        "0026_run_groups",
        "0027_assistant_settings",
        "0028_project_pins",
        "0029_series_samples",
        "0030_org_leaderboard",
        "0031_curve_migration",
        "0032_run_rewinds",
        "0033_metric_overviews",
        "0034_leaderboard_boards",
        "0035_packed_curves",
        "0038_s3_bucket_purge_leases",
        "0039_run_values_autovacuum",
        "0040_run_pk_reservations",
        "0041_invalidate_on_changed_rows",
        "0042_s3_outbox",
        "0043_run_files_on_s3",
        "0044_comments",
    ]

    server = make_flock(database_url=url)  # the backfill rebuilds system metrics' chunks
    api = server.client()
    assert api.run_history("p", "r1", keys="loss")["loss"] == {"x": [0, 1], "y": [1.0, 0.5]}
    system = api.run_history("p", "r1", stream="system", keys="system.cpu")["system.cpu"]
    assert system == {"x": [1.0, 2.0, 3.0], "y": [0.0, 10.0, 20.0]}

    async def streams() -> list[tuple[str, str]]:
        conn = await asyncpg.connect(url)
        try:
            rows = await conn.fetch("SELECT stream, key FROM series_chunks")
            return sorted((r[0], r[1]) for r in rows)  # Python order; collations differ
        finally:
            await conn.close()

    assert asyncio.run(streams()) == [
        ("history", "_step"),
        ("history", "loss"),
        ("system", "_runtime"),
        ("system", "system.cpu"),
    ]


def test_0003_creates_projects_from_runs(postgres: Any, make_flock: Flocks, tmp_path: Path) -> None:
    """Runs written before projects were records get a project each, from their names."""
    url = postgres.create(migrated=False)
    before = tmp_path / "before"
    before.mkdir()
    for name in ("0001_initial.sql", "0002_system_metrics.sql"):
        shutil.copy(Migrations().directory / name, before)
    asyncio.run(Migrations(before).apply(url))

    async def seed() -> None:
        conn = await asyncpg.connect(url)
        try:
            await conn.executemany(
                "INSERT INTO runs (entity, project, name, state, created_at, updated_at, "
                "heartbeat_at) VALUES ($1, $2, $3, 'finished', "
                "to_timestamp($4), to_timestamp($4), to_timestamp($4))",
                [
                    ("flock", "p", "r1", 100.0),
                    ("flock", "p", "r2", 50.0),
                    ("flock", "q", "r1", 75.0),
                    ("lab", "p", "r1", 10.0),
                ],
            )
        finally:
            await conn.close()

    asyncio.run(seed())
    shutil.copy(Migrations().directory / "0003_projects.sql", before)
    assert asyncio.run(Migrations(before).apply(url)) == ["0003_projects"]

    async def schema() -> tuple[list, list]:
        conn = await asyncpg.connect(url)
        try:
            projects = await conn.fetch(
                "SELECT entity, name, extract(epoch FROM created_at)::float8 FROM projects"
            )
            constraints = await conn.fetch(
                "SELECT conname FROM pg_constraint WHERE conrelid = 'runs'::regclass "
                "AND contype = 'u'"
            )
            return sorted(tuple(p) for p in projects), [c[0] for c in constraints]
        finally:
            await conn.close()

    projects, unique = asyncio.run(schema())
    assert projects == [("flock", "p", 50.0), ("flock", "q", 75.0), ("lab", "p", 10.0)]
    assert unique == ["runs_project_pk_name_key"]
    assert asyncio.run(Migrations().apply(url)) == [
        "0004_orgs_and_users",
        "0005_gpus_and_budgets",
        "0006_avatars",
        "0007_org_imports",
        "0008_org_display_names",
        "0009_budget_management",
        "0010_cli_sessions",
        "0011_s3",
        "0012_reserve_storage",
        "0013_postgres_only",
        "0014_datasets",
        "0015_models",
        "0016_public_projects",
        "0017_project_creators",
        "0018_hf_imports",
        "0019_bulk_select",
        "0020_instances",
        "0021_dataset_grants",
        "0022_dataset_forks",
        "0023_project_scopes",
        "0025_eval_links",
        "0026_run_groups",
        "0027_assistant_settings",
        "0028_project_pins",
        "0029_series_samples",
        "0030_org_leaderboard",
        "0031_curve_migration",
        "0032_run_rewinds",
        "0033_metric_overviews",
        "0034_leaderboard_boards",
        "0035_packed_curves",
        "0038_s3_bucket_purge_leases",
        "0039_run_values_autovacuum",
        "0040_run_pk_reservations",
        "0041_invalidate_on_changed_rows",
        "0042_s3_outbox",
        "0043_run_files_on_s3",
        "0044_comments",
    ]

    api = make_flock(database_url=url).client()
    assert api.runs("p")["ids"] == ["r1", "r2"]  # newest first
    assert api.runs("p", entity="lab")["ids"] == ["r1"]
    assert api.get("/api/v1/projects/flock/q").json()["run_count"] == 1


def test_0004_creates_orgs_from_entities(postgres: Any, make_flock: Flocks, tmp_path: Path) -> None:
    """Entities of existing projects become orgs; the first account then administers them all."""
    url = postgres.create(migrated=False)
    before = tmp_path / "before"
    before.mkdir()
    for path in Migrations().files()[:3]:
        shutil.copy(path, before)
    asyncio.run(Migrations(before).apply(url))

    async def seed() -> None:
        conn = await asyncpg.connect(url)
        try:
            for entity, project, run in (("flock", "p", "r1"), ("lab", "p", "r1")):
                pk = await conn.fetchval(
                    "INSERT INTO projects (entity, name, created_at, updated_at) "
                    "VALUES ($1, $2, now(), now()) RETURNING pk",
                    entity,
                    project,
                )
                await conn.execute(
                    "INSERT INTO runs (project_pk, name, state, created_at, updated_at, "
                    "heartbeat_at) VALUES ($1, $2, 'finished', now(), now(), now())",
                    pk,
                    run,
                )
        finally:
            await conn.close()

    asyncio.run(seed())
    assert asyncio.run(Migrations().apply(url)) == [
        "0004_orgs_and_users",
        "0005_gpus_and_budgets",
        "0006_avatars",
        "0007_org_imports",
        "0008_org_display_names",
        "0009_budget_management",
        "0010_cli_sessions",
        "0011_s3",
        "0012_reserve_storage",
        "0013_postgres_only",
        "0014_datasets",
        "0015_models",
        "0016_public_projects",
        "0017_project_creators",
        "0018_hf_imports",
        "0019_bulk_select",
        "0020_instances",
        "0021_dataset_grants",
        "0022_dataset_forks",
        "0023_project_scopes",
        "0025_eval_links",
        "0026_run_groups",
        "0027_assistant_settings",
        "0028_project_pins",
        "0029_series_samples",
        "0030_org_leaderboard",
        "0031_curve_migration",
        "0032_run_rewinds",
        "0033_metric_overviews",
        "0034_leaderboard_boards",
        "0035_packed_curves",
        "0038_s3_bucket_purge_leases",
        "0039_run_values_autovacuum",
        "0040_run_pk_reservations",
        "0041_invalidate_on_changed_rows",
        "0042_s3_outbox",
        "0043_run_files_on_s3",
        "0044_comments",
    ]

    async def rows() -> list:
        conn = await asyncpg.connect(url)
        try:
            return await conn.fetch(
                "SELECT o.name, p.name, r.owner_pk FROM runs r "
                "JOIN projects p ON p.pk = r.project_pk JOIN orgs o ON o.pk = p.org_pk"
            )
        finally:
            await conn.close()

    assert sorted(tuple(r) for r in asyncio.run(rows())) == [
        ("flock", "p", None),
        ("lab", "p", None),
    ]
    api = make_flock(database_url=url).client()
    assert api.get("/api/v1/projects/lab/p/runs/r1").json()["owner"] is None
    orgs = api.get("/api/v1/orgs").json()["orgs"]
    assert [(o["name"], o["role"], o["member_count"]) for o in orgs] == [
        ("flock", "admin", 1),
        ("lab", "admin", 1),
    ]


def test_0005_fills_the_usage_ledger_and_reads_uploaded_gpus(
    postgres: Any, make_flock: Flocks, tmp_path: Path
) -> None:
    """Runs logged before 0005 are billed from creation to their last heartbeat, split by
    month, and the GPUs in their already uploaded metadata are read on startup."""
    url = postgres.create(migrated=False)
    before = tmp_path / "before"
    before.mkdir()
    for path in Migrations().files()[:4]:
        shutil.copy(path, before)
    asyncio.run(Migrations(before).apply(url))

    async def seed() -> int:
        conn = await asyncpg.connect(url)
        try:
            org = await conn.fetchval(
                "INSERT INTO orgs (name, created_at, updated_at) VALUES ('flock', now(), now()) "
                "RETURNING pk"
            )
            project = await conn.fetchval(
                "INSERT INTO projects (org_pk, name, created_at, updated_at) "
                "VALUES ($1, 'p', now(), now()) RETURNING pk",
                org,
            )
            # Alive from 23:00 on September 30th to 01:00 on October 1st (UTC).
            run = await conn.fetchval(
                "INSERT INTO runs (project_pk, name, state, created_at, updated_at, heartbeat_at) "
                "VALUES ($1, 'r1', 'finished', '2026-09-30 23:00+00', now(), "
                "'2026-10-01 01:00+00') RETURNING pk",
                project,
            )
            await conn.execute(
                "INSERT INTO run_files (run_pk, name, size, updated_at) "
                "VALUES ($1, 'wandb-metadata.json', 10, now())",
                run,
            )
            return run
        finally:
            await conn.close()

    run_pk = asyncio.run(seed())
    assert asyncio.run(Migrations().apply(url)) == [
        "0005_gpus_and_budgets",
        "0006_avatars",
        "0007_org_imports",
        "0008_org_display_names",
        "0009_budget_management",
        "0010_cli_sessions",
        "0011_s3",
        "0012_reserve_storage",
        "0013_postgres_only",
        "0014_datasets",
        "0015_models",
        "0016_public_projects",
        "0017_project_creators",
        "0018_hf_imports",
        "0019_bulk_select",
        "0020_instances",
        "0021_dataset_grants",
        "0022_dataset_forks",
        "0023_project_scopes",
        "0025_eval_links",
        "0026_run_groups",
        "0027_assistant_settings",
        "0028_project_pins",
        "0029_series_samples",
        "0030_org_leaderboard",
        "0031_curve_migration",
        "0032_run_rewinds",
        "0033_metric_overviews",
        "0034_leaderboard_boards",
        "0035_packed_curves",
        "0038_s3_bucket_purge_leases",
        "0039_run_values_autovacuum",
        "0040_run_pk_reservations",
        "0041_invalidate_on_changed_rows",
        "0042_s3_outbox",
        "0043_run_files_on_s3",
        "0044_comments",
    ]
    # The upload is in the bucket already, as it is after a move to S3.
    first = make_flock(database_url=url)
    org = first.call(first.store.org("flock"))
    metadata = json.dumps({"gpu": "NVIDIA H100 80GB HBM3", "gpu_count": 2}).encode()
    first.call(first.store.flush())  # startup GPU detection runs in the background
    first.call(first.store.files.put(org, run_pk, "wandb-metadata.json", metadata))
    first.call(first.store.db.execute("UPDATE runs SET gpu_type = NULL, gpu_count = NULL"))
    first.stop()

    server = make_flock(reuse=first)
    server.call(server.store.flush())
    api = server.client()
    run = api.get("/api/v1/projects/flock/p/runs/r1").json()
    assert (run["gpu_type"], run["gpu_count"], run["runtime"]) == ("H100", 2, 7200.0)
    api.patch("/api/v1/orgs/flock/billing", {"rates": {"H100": 10}})
    for month in ("2026-09", "2026-10"):
        budget = api.get("/api/v1/orgs/flock/budget", month=month).json()
        assert (budget["gpu_hours"], budget["spent"]) == (2.0, 20.0)  # an hour, 2 GPUs, each


def test_0008_shows_existing_orgs_by_their_name(
    postgres: Any, make_flock: Flocks, tmp_path: Path
) -> None:
    """Organizations from before display names are shown as they were named, and keep that
    name as their ID."""
    url = postgres.create(migrated=False)
    before = tmp_path / "before"
    before.mkdir()
    for path in Migrations().files()[:7]:
        shutil.copy(path, before)
    asyncio.run(Migrations(before).apply(url))

    async def seed() -> None:
        conn = await asyncpg.connect(url)
        try:
            await conn.executemany(
                "INSERT INTO orgs (name, created_at, updated_at) VALUES ($1, now(), now())",
                [("flock",), ("Cerulean Labs",)],
            )
        finally:
            await conn.close()

    asyncio.run(seed())
    assert asyncio.run(Migrations().apply(url)) == [
        "0008_org_display_names",
        "0009_budget_management",
        "0010_cli_sessions",
        "0011_s3",
        "0012_reserve_storage",
        "0013_postgres_only",
        "0014_datasets",
        "0015_models",
        "0016_public_projects",
        "0017_project_creators",
        "0018_hf_imports",
        "0019_bulk_select",
        "0020_instances",
        "0021_dataset_grants",
        "0022_dataset_forks",
        "0023_project_scopes",
        "0025_eval_links",
        "0026_run_groups",
        "0027_assistant_settings",
        "0028_project_pins",
        "0029_series_samples",
        "0030_org_leaderboard",
        "0031_curve_migration",
        "0032_run_rewinds",
        "0033_metric_overviews",
        "0034_leaderboard_boards",
        "0035_packed_curves",
        "0038_s3_bucket_purge_leases",
        "0039_run_values_autovacuum",
        "0040_run_pk_reservations",
        "0041_invalidate_on_changed_rows",
        "0042_s3_outbox",
        "0043_run_files_on_s3",
        "0044_comments",
    ]

    async def nullable() -> str:
        conn = await asyncpg.connect(url)
        try:
            return await conn.fetchval(
                "SELECT is_nullable FROM information_schema.columns "
                "WHERE table_name = 'orgs' AND column_name = 'display_name'"
            )
        finally:
            await conn.close()

    assert asyncio.run(nullable()) == "NO"
    api = make_flock(database_url=url).client()
    orgs = api.get("/api/v1/orgs").json()["orgs"]
    assert [(o["name"], o["display_name"]) for o in orgs] == [
        ("Cerulean Labs", "Cerulean Labs"),
        ("flock", "flock"),
    ]
    renamed = api.patch("/api/v1/orgs/Cerulean%20Labs", {"display_name": "Cerulean"}).json()
    assert (renamed["name"], renamed["display_name"]) == ("Cerulean Labs", "Cerulean")


def test_0009_keeps_the_spend_of_projects_deleted_before_it(
    postgres: Any, make_flock: Flocks, tmp_path: Path
) -> None:
    """Spend of projects deleted before 0009 is one deleted project per org, without a name,
    which admins can leave out of the budget like any other."""
    url = postgres.create(migrated=False)
    before = tmp_path / "before"
    before.mkdir()
    for path in Migrations().files()[:8]:
        shutil.copy(path, before)
    asyncio.run(Migrations(before).apply(url))

    async def seed() -> None:
        conn = await asyncpg.connect(url)
        try:
            org = await conn.fetchval(
                "INSERT INTO orgs (name, display_name, created_at, updated_at) "
                "VALUES ('flock', 'flock', now(), now()) RETURNING pk"
            )
            await conn.execute(
                "INSERT INTO gpu_rates (org_pk, gpu_type, hourly_cost) VALUES ($1, 'H100', 10)",
                org,
            )
            await conn.executemany(
                "INSERT INTO gpu_usage (org_pk, run_name, month, seconds, gpu_type, gpu_count) "
                "VALUES ($1, $2, date_trunc('month', now() AT TIME ZONE 'UTC'), 3600, 'H100', 1)",
                [(org, "r1"), (org, "r2")],
            )
        finally:
            await conn.close()

    asyncio.run(seed())
    assert asyncio.run(Migrations().apply(url)) == [
        "0009_budget_management",
        "0010_cli_sessions",
        "0011_s3",
        "0012_reserve_storage",
        "0013_postgres_only",
        "0014_datasets",
        "0015_models",
        "0016_public_projects",
        "0017_project_creators",
        "0018_hf_imports",
        "0019_bulk_select",
        "0020_instances",
        "0021_dataset_grants",
        "0022_dataset_forks",
        "0023_project_scopes",
        "0025_eval_links",
        "0026_run_groups",
        "0027_assistant_settings",
        "0028_project_pins",
        "0029_series_samples",
        "0030_org_leaderboard",
        "0031_curve_migration",
        "0032_run_rewinds",
        "0033_metric_overviews",
        "0034_leaderboard_boards",
        "0035_packed_curves",
        "0038_s3_bucket_purge_leases",
        "0039_run_values_autovacuum",
        "0040_run_pk_reservations",
        "0041_invalidate_on_changed_rows",
        "0042_s3_outbox",
        "0043_run_files_on_s3",
        "0044_comments",
    ]
    api = make_flock(database_url=url).client()
    (deleted,) = api.get("/api/v1/orgs/flock/budget/deleted-projects").json()["deleted_projects"]
    assert (deleted["name"], deleted["deleted_at"], deleted["runs"]) == (None, None, 2)
    assert (deleted["cost"], deleted["excluded"]) == (20.0, False)
    assert api.get("/api/v1/orgs/flock/budget").json()["spent"] == 20.0
    path = f"/api/v1/orgs/flock/budget/deleted-projects/{deleted['id']}"
    assert api.patch(path, {"excluded": True}).status == 200
    assert api.get("/api/v1/orgs/flock/budget").json()["spent"] == 0


def test_0012_refuses_an_org_named_storage(postgres: Any, tmp_path: Path) -> None:
    """The Storage tab takes `/storage/`: an org of that name stops the migration, with a
    message saying what to do, and the migration runs once it's renamed."""
    url = postgres.create(migrated=False)
    before = tmp_path / "before"
    before.mkdir()
    for path in Migrations().files()[:11]:
        shutil.copy(path, before)
    asyncio.run(Migrations(before).apply(url))

    async def execute(query: str) -> None:
        conn = await asyncpg.connect(url)
        try:
            await conn.execute(query)
        finally:
            await conn.close()

    asyncio.run(
        execute(
            "INSERT INTO orgs (name, display_name, created_at, updated_at) "
            "VALUES ('Storage', 'Storage', now(), now())"
        )
    )
    with pytest.raises(asyncpg.RaiseError, match='named "storage"'):
        asyncio.run(Migrations().apply(url))
    asyncio.run(execute("UPDATE orgs SET name = 'storage-team' WHERE name = 'Storage'"))
    assert asyncio.run(Migrations().apply(url)) == [
        "0012_reserve_storage",
        "0013_postgres_only",
        "0014_datasets",
        "0015_models",
        "0016_public_projects",
        "0017_project_creators",
        "0018_hf_imports",
        "0019_bulk_select",
        "0020_instances",
        "0021_dataset_grants",
        "0022_dataset_forks",
        "0023_project_scopes",
        "0025_eval_links",
        "0026_run_groups",
        "0027_assistant_settings",
        "0028_project_pins",
        "0029_series_samples",
        "0030_org_leaderboard",
        "0031_curve_migration",
        "0032_run_rewinds",
        "0033_metric_overviews",
        "0034_leaderboard_boards",
        "0035_packed_curves",
        "0038_s3_bucket_purge_leases",
        "0039_run_values_autovacuum",
        "0040_run_pk_reservations",
        "0041_invalidate_on_changed_rows",
        "0042_s3_outbox",
        "0043_run_files_on_s3",
        "0044_comments",
    ]


def test_0013_moves_runs_into_the_run_table_and_series_chunks(
    postgres: Any, make_flock: Flocks, tmp_path: Path
) -> None:
    """Runs from before 0013 get their values, columns, metrics and chunks: compacted series
    are copied in SQL, uncompacted ones (an active run's) rebuilt from raw lines, and configs
    and summaries holding NaN read leniently. An interrupted backfill resumes."""
    url = postgres.create(migrated=False)
    before = tmp_path / "before"
    before.mkdir()
    for path in Migrations().files()[:12]:
        shutil.copy(path, before)
    asyncio.run(Migrations(before).apply(url))
    loss, step = Series(), Series()
    loss.extend([0, 1, 2], [1.0, 0.5, 0.25])
    step.extend([0, 1, 2], [0.0, 1.0, 2.0])

    async def seed() -> tuple[int, int]:
        conn = await asyncpg.connect(url)
        try:
            org = await conn.fetchval(
                "INSERT INTO orgs (name, display_name, created_at, updated_at) "
                "VALUES ('flock', 'flock', now(), now()) RETURNING pk"
            )
            project = await conn.fetchval(
                "INSERT INTO projects (org_pk, name, created_at, updated_at) "
                "VALUES ($1, 'p', now(), now()) RETURNING pk",
                org,
            )
            done = await conn.fetchval(
                "INSERT INTO runs (project_pk, name, state, created_at, updated_at, heartbeat_at, "
                "config, summary, tags, history_line_count, history_compacted_line_count) "
                "VALUES ($1, 'done', 'finished', now() - interval '1 hour', now(), now(), $2, $3, "
                "'{base}', 3, 3) RETURNING pk",
                project,
                '{"lr": {"value": NaN}, "opt": {"value": "adam"}, "_wandb": {"value": {}}}',
                '{"loss": NaN, "acc": 0.5, "nested": {"x": 1}, "_wandb": {"runtime": 3}}',
            )
            await conn.executemany(
                "INSERT INTO history_columns (run_pk, stream, key, n, data) "
                "VALUES ($1, 'history', $2, 3, $3)",
                [(done, "loss", loss.encode()), (done, "_step", step.encode())],
            )
            live = await conn.fetchval(
                "INSERT INTO runs (project_pk, name, state, created_at, updated_at, heartbeat_at, "
                "history_line_count, events_line_count) "
                "VALUES ($1, 'live', 'running', now(), now(), now(), 2, 2) RETURNING pk",
                project,
            )
            await conn.executemany(
                "INSERT INTO history (run_pk, line, data) VALUES ($1, $2, $3)",
                [(live, i, json.dumps({"_step": i, "loss": 2.0 - i})) for i in range(2)],
            )
            await conn.executemany(
                "INSERT INTO events (run_pk, line, data) VALUES ($1, $2, $3)",
                [(live, i, json.dumps({"_runtime": i, "system.cpu": 10 * i})) for i in range(2)],
            )
            return done, live
        finally:
            await conn.close()

    done, live = asyncio.run(seed())
    assert asyncio.run(Migrations().apply(url)) == [
        "0013_postgres_only",
        "0014_datasets",
        "0015_models",
        "0016_public_projects",
        "0017_project_creators",
        "0018_hf_imports",
        "0019_bulk_select",
        "0020_instances",
        "0021_dataset_grants",
        "0022_dataset_forks",
        "0023_project_scopes",
        "0025_eval_links",
        "0026_run_groups",
        "0027_assistant_settings",
        "0028_project_pins",
        "0029_series_samples",
        "0030_org_leaderboard",
        "0031_curve_migration",
        "0032_run_rewinds",
        "0033_metric_overviews",
        "0034_leaderboard_boards",
        "0035_packed_curves",
        "0038_s3_bucket_purge_leases",
        "0039_run_values_autovacuum",
        "0040_run_pk_reservations",
        "0041_invalidate_on_changed_rows",
        "0042_s3_outbox",
        "0043_run_files_on_s3",
        "0044_comments",
    ]

    reports = []

    def interrupt(message: str, **fields: object) -> None:
        reports.append(message)
        if len(reports) == 2:  # after the first batch
            raise RuntimeError("interrupted")

    with pytest.MonkeyPatch.context() as patch, pytest.raises(RuntimeError, match="interrupted"):
        patch.setattr(backfill_module.log, "info", interrupt)
        asyncio.run(backfill_module.backfill(url, batch=1))
    assert asyncio.run(backfill_module.backfill(url)) == 1  # the rest

    async def read() -> dict:
        conn = await asyncpg.connect(url)
        try:
            return {
                "values": {
                    (r[0], r[1]): r[2:]
                    for r in await conn.fetch(
                        "SELECT run_pk, key, num, txt, obj::text FROM run_values"
                    )
                },
                "keys": {
                    r[0]: tuple(r[1:])
                    for r in await conn.fetch(
                        "SELECT key, int_only, runs, nums, strs, bools, lists, objects "
                        "FROM project_keys"
                    )
                },
                "chunks": sorted(
                    tuple(r)
                    for r in await conn.fetch(
                        "SELECT run_pk, stream, key, first_line, n FROM series_chunks"
                    )
                ),
                "metrics": sorted(tuple(r) for r in await conn.fetch("SELECT * FROM run_metrics")),
                "left": await conn.fetchval("SELECT count(*) FROM backfill"),
            }
        finally:
            await conn.close()

    found = asyncio.run(read())
    assert found["left"] == 0
    stored = found["values"]
    assert math.isnan(stored[(done, "config.lr")][0])
    assert math.isnan(stored[(done, "summary.loss")][0])
    assert stored[(done, "config.opt")] == (None, "adam", None)
    assert stored[(done, "summary.acc")] == (0.5, None, None)
    assert stored[(done, "summary.nested.x")] == (1.0, None, None)
    assert stored[(done, "tags")] == (None, None, '["base"]')
    assert stored[(live, "state")] == (None, "running", None)
    assert (live, "tags") in stored and (live, "summary.acc") not in stored
    assert not any(key.endswith("_wandb") or "._wandb" in key for _, key in stored)
    keys = found["keys"]
    assert keys["state"] == (True, 2, 0, 2, 0, 0, 0)
    assert keys["summary.acc"] == (False, 1, 1, 0, 0, 0, 0)
    assert keys["summary.nested.x"] == (True, 1, 1, 0, 0, 0, 0)
    assert keys["tags"] == (True, 2, 0, 0, 0, 2, 0)
    assert found["chunks"] == sorted(
        [
            (done, "history", "_step", 0, 3),
            (done, "history", "loss", 0, 3),
            (live, "history", "_step", 0, 2),
            (live, "history", "loss", 0, 2),
            (live, "system", "_runtime", 0, 2),
            (live, "system", "system.cpu", 0, 2),
        ]
    )
    assert (live, "system", "system.cpu") in found["metrics"]

    api = make_flock(database_url=url).client()
    assert api.run_history("p", "done", keys="loss")["loss"]["y"] == [1.0, 0.5, 0.25]
    assert api.run_history("p", "live", keys="loss")["loss"] == {"x": [0, 1], "y": [2.0, 1.0]}
    cpu = api.run_history("p", "live", stream="system", keys="system.cpu")["system.cpu"]
    assert cpu == {"x": [0.0, 1.0], "y": [0.0, 10.0]}
    assert api.runs("p", filter={"summary.acc": {"$gt": 0.4}})["ids"] == ["done"]
    assert api.runs("p", filter={"config.opt": "adam"}, columns=["config.lr"])["data"] == {
        "config.lr": [None]  # NaN, served as null
    }


def test_0014_refuses_an_org_named_datasets(postgres: Any, tmp_path: Path) -> None:
    """The Datasets tab takes `/datasets/`, as Storage took `/storage/` (0012)."""
    url = postgres.create(migrated=False)
    before = tmp_path / "before"
    before.mkdir()
    for path in Migrations().files()[:13]:
        shutil.copy(path, before)
    asyncio.run(Migrations(before).apply(url))

    async def execute(query: str) -> None:
        conn = await asyncpg.connect(url)
        try:
            await conn.execute(query)
        finally:
            await conn.close()

    asyncio.run(
        execute(
            "INSERT INTO orgs (name, display_name, created_at, updated_at) "
            "VALUES ('datasets', 'Datasets', now(), now())"
        )
    )
    with pytest.raises(asyncpg.RaiseError, match='named "datasets"'):
        asyncio.run(Migrations().apply(url))
    asyncio.run(execute("UPDATE orgs SET name = 'data-team' WHERE name = 'datasets'"))
    assert asyncio.run(Migrations().apply(url)) == [
        "0014_datasets",
        "0015_models",
        "0016_public_projects",
        "0017_project_creators",
        "0018_hf_imports",
        "0019_bulk_select",
        "0020_instances",
        "0021_dataset_grants",
        "0022_dataset_forks",
        "0023_project_scopes",
        "0025_eval_links",
        "0026_run_groups",
        "0027_assistant_settings",
        "0028_project_pins",
        "0029_series_samples",
        "0030_org_leaderboard",
        "0031_curve_migration",
        "0032_run_rewinds",
        "0033_metric_overviews",
        "0034_leaderboard_boards",
        "0035_packed_curves",
        "0038_s3_bucket_purge_leases",
        "0039_run_values_autovacuum",
        "0040_run_pk_reservations",
        "0041_invalidate_on_changed_rows",
        "0042_s3_outbox",
        "0043_run_files_on_s3",
        "0044_comments",
    ]


def test_0015_refuses_an_org_named_models(postgres: Any, tmp_path: Path) -> None:
    """The Models tab takes `/models/`, as Datasets took `/datasets/` (0014)."""
    url = postgres.create(migrated=False)
    before = tmp_path / "before"
    before.mkdir()
    for path in Migrations().files()[:14]:
        shutil.copy(path, before)
    asyncio.run(Migrations(before).apply(url))

    async def execute(query: str) -> None:
        conn = await asyncpg.connect(url)
        try:
            await conn.execute(query)
        finally:
            await conn.close()

    asyncio.run(
        execute(
            "INSERT INTO orgs (name, display_name, created_at, updated_at) "
            "VALUES ('models', 'Models', now(), now())"
        )
    )
    with pytest.raises(asyncpg.RaiseError, match='named "models"'):
        asyncio.run(Migrations().apply(url))
    asyncio.run(execute("UPDATE orgs SET name = 'model-team' WHERE name = 'models'"))
    assert asyncio.run(Migrations().apply(url)) == [
        "0015_models",
        "0016_public_projects",
        "0017_project_creators",
        "0018_hf_imports",
        "0019_bulk_select",
        "0020_instances",
        "0021_dataset_grants",
        "0022_dataset_forks",
        "0023_project_scopes",
        "0025_eval_links",
        "0026_run_groups",
        "0027_assistant_settings",
        "0028_project_pins",
        "0029_series_samples",
        "0030_org_leaderboard",
        "0031_curve_migration",
        "0032_run_rewinds",
        "0033_metric_overviews",
        "0034_leaderboard_boards",
        "0035_packed_curves",
        "0038_s3_bucket_purge_leases",
        "0039_run_values_autovacuum",
        "0040_run_pk_reservations",
        "0041_invalidate_on_changed_rows",
        "0042_s3_outbox",
        "0043_run_files_on_s3",
        "0044_comments",
    ]


def test_0016_leaves_existing_projects_and_datasets_private(postgres: Any, tmp_path: Path) -> None:
    url = postgres.create(migrated=False)
    before = tmp_path / "before"
    before.mkdir()
    for path in Migrations().files()[:15]:
        shutil.copy(path, before)
    asyncio.run(Migrations(before).apply(url))

    async def run(query: str) -> list:
        conn = await asyncpg.connect(url)
        try:
            return await conn.fetch(query)
        finally:
            await conn.close()

    asyncio.run(
        run(
            "WITH o AS (INSERT INTO orgs (name, display_name, created_at, updated_at) "
            "VALUES ('lab', 'Lab', now(), now()) RETURNING pk) "
            "INSERT INTO projects (org_pk, name, created_at, updated_at) "
            "SELECT pk, name, now(), now() FROM o, unnest(ARRAY['a', 'b']) AS name"
        )
    )
    assert asyncio.run(Migrations().apply(url)) == [
        "0016_public_projects",
        "0017_project_creators",
        "0018_hf_imports",
        "0019_bulk_select",
        "0020_instances",
        "0021_dataset_grants",
        "0022_dataset_forks",
        "0023_project_scopes",
        "0025_eval_links",
        "0026_run_groups",
        "0027_assistant_settings",
        "0028_project_pins",
        "0029_series_samples",
        "0030_org_leaderboard",
        "0031_curve_migration",
        "0032_run_rewinds",
        "0033_metric_overviews",
        "0034_leaderboard_boards",
        "0035_packed_curves",
        "0038_s3_bucket_purge_leases",
        "0039_run_values_autovacuum",
        "0040_run_pk_reservations",
        "0041_invalidate_on_changed_rows",
        "0042_s3_outbox",
        "0043_run_files_on_s3",
        "0044_comments",
    ]
    rows = asyncio.run(run("SELECT name, visibility FROM projects ORDER BY name"))
    assert [tuple(row) for row in rows] == [("a", "private"), ("b", "private")]
    assert asyncio.run(run("SELECT * FROM private_datasets")) == []
    # The private-default migration closes both existing and future orgs.
    asyncio.run(
        run(
            "INSERT INTO orgs (name, display_name, created_at, updated_at) "
            "VALUES ('new', 'New', now(), now())"
        )
    )
    rows = asyncio.run(run("SELECT name, open_datasets FROM orgs ORDER BY name"))
    assert [tuple(row) for row in rows] == [("lab", False), ("new", False)]


def test_0017_credits_each_project_to_its_earliest_runs_owner(
    postgres: Any, tmp_path: Path
) -> None:
    url = postgres.create(migrated=False)
    before = tmp_path / "before"
    before.mkdir()
    for path in Migrations().files()[:16]:
        shutil.copy(path, before)
    asyncio.run(Migrations(before).apply(url))

    async def run(query: str) -> list:
        conn = await asyncpg.connect(url)
        try:
            return await conn.fetch(query)
        finally:
            await conn.close()

    # Project a: ann's run, then bob's; b: only an ownerless run; c: no runs.
    asyncio.run(
        run(
            """
            WITH o AS (
                INSERT INTO orgs (name, display_name, created_at, updated_at)
                VALUES ('lab', 'Lab', now(), now()) RETURNING pk
            ), u AS (
                INSERT INTO users (email, name, created_at)
                VALUES ('ann@x.io', 'ann', now()), ('bob@x.io', 'bob', now()) RETURNING pk, name
            ), p AS (
                INSERT INTO projects (org_pk, name, created_at, updated_at)
                SELECT o.pk, name, now(), now() FROM o, unnest(ARRAY['a', 'b', 'c']) AS name
                RETURNING pk, name
            )
            INSERT INTO runs (project_pk, name, state, created_at, updated_at, heartbeat_at,
                              owner_pk)
            SELECT p.pk, r.run, 'finished', r.at, r.at, r.at, u.pk
            FROM (VALUES ('a', 'r2', 'bob', now()), ('a', 'r1', 'ann', now() - interval '1 day'),
                         ('b', 'r1', NULL, now())) AS r (project, run, owner, at)
            JOIN p ON p.name = r.project LEFT JOIN u ON u.name = r.owner
            """
        )
    )
    assert asyncio.run(Migrations().apply(url)) == [
        "0017_project_creators",
        "0018_hf_imports",
        "0019_bulk_select",
        "0020_instances",
        "0021_dataset_grants",
        "0022_dataset_forks",
        "0023_project_scopes",
        "0025_eval_links",
        "0026_run_groups",
        "0027_assistant_settings",
        "0028_project_pins",
        "0029_series_samples",
        "0030_org_leaderboard",
        "0031_curve_migration",
        "0032_run_rewinds",
        "0033_metric_overviews",
        "0034_leaderboard_boards",
        "0035_packed_curves",
        "0038_s3_bucket_purge_leases",
        "0039_run_values_autovacuum",
        "0040_run_pk_reservations",
        "0041_invalidate_on_changed_rows",
        "0042_s3_outbox",
        "0043_run_files_on_s3",
        "0044_comments",
    ]
    rows = asyncio.run(
        run(
            "SELECT p.name, u.name FROM projects p LEFT JOIN users u ON u.pk = p.created_by "
            "ORDER BY p.name"
        )
    )
    assert [tuple(row) for row in rows] == [("a", "ann"), ("b", None), ("c", None)]


def test_dataset_grants_close_all_orgs_and_keep_old_workers_compatible(
    postgres: Any, tmp_path: Path
) -> None:
    url = postgres.create(migrated=False)
    before = tmp_path / "before-grants"
    before.mkdir()
    for path in Migrations().files():
        if int(path.name[:4]) <= 20:
            shutil.copy(path, before / path.name)
    old = Migrations(before)
    asyncio.run(old.apply(url))

    async def scenario() -> None:
        from app.api.src.db.instances import Instance

        conn = await asyncpg.connect(url)
        try:
            await conn.execute(
                "INSERT INTO orgs (name, display_name, created_at, updated_at, open_datasets) "
                "VALUES ('open', 'Open', now(), now(), true), "
                "('closed', 'Closed', now(), now(), false)"
            )
            await conn.execute(
                "INSERT INTO private_datasets (org_pk, path) "
                "SELECT pk, 'exam' FROM orgs WHERE name = 'open'"
            )
            flags = await conn.fetch("SELECT * FROM private_datasets")
            assert await Migrations().apply(url) == [
                "0021_dataset_grants",
                "0022_dataset_forks",
                "0023_project_scopes",
                "0025_eval_links",
                "0026_run_groups",
                "0027_assistant_settings",
                "0028_project_pins",
                "0029_series_samples",
                "0030_org_leaderboard",
                "0031_curve_migration",
                "0032_run_rewinds",
                "0033_metric_overviews",
                "0034_leaderboard_boards",
                "0035_packed_curves",
                "0038_s3_bucket_purge_leases",
                "0039_run_values_autovacuum",
                "0040_run_pk_reservations",
                "0041_invalidate_on_changed_rows",
                "0042_s3_outbox",
                "0043_run_files_on_s3",
                "0044_comments",
            ]
            assert await Migrations().apply(url) == []
            assert await conn.fetch("SELECT * FROM private_datasets") == flags
            assert await conn.fetch("SELECT * FROM public_datasets") == []
            assert not await conn.fetchval("SELECT bool_or(open_datasets) FROM orgs")
            await old.check(conn)
            assert await old.apply(url) == []
            # The old sweep cannot reopen the flag; its transaction's private flags roll back.
            with pytest.raises(asyncpg.CheckViolationError):
                async with conn.transaction():
                    await conn.execute(
                        "INSERT INTO private_datasets (org_pk, path) "
                        "SELECT pk, 'old-sweep' FROM orgs WHERE name = 'open'"
                    )
                    await conn.execute("UPDATE orgs SET open_datasets = true")
            assert await conn.fetch("SELECT * FROM private_datasets") == flags
            await conn.execute(
                "INSERT INTO orgs (name, display_name, created_at, updated_at) "
                "VALUES ('new', 'New', now(), now())"
            )
            assert not await conn.fetchval("SELECT open_datasets FROM orgs WHERE name = 'new'")
        finally:
            await conn.close()
        async with asyncpg.create_pool(url) as pool:
            for kind in ("api", "s3"):
                instance = Instance(pool, kind, old)
                await instance.start()
                await instance.beat()
                await instance.close()

    asyncio.run(scenario())


def test_0025_keeps_the_eval_links_table_an_early_0015_made(postgres: Any, tmp_path: Path) -> None:
    """0015 made `model_version_runs` until 014's review took it out (7.5), and a database
    keeps whatever it applied, so 0025 must work with and without the table."""
    url = postgres.create(migrated=False)
    before = tmp_path / "before"
    before.mkdir()
    for path in Migrations().files():
        if int(path.name[:4]) < 25:  # every migration before 0025
            shutil.copy(path, before)
    asyncio.run(Migrations(before).apply(url))

    async def scenario() -> list[str]:
        conn = await asyncpg.connect(url)
        try:
            # The table as the early 0015 made it, with its index.
            await conn.execute(
                "CREATE TABLE model_version_runs ("
                "version_pk bigint NOT NULL REFERENCES model_versions ON DELETE CASCADE, "
                "run_pk bigint NOT NULL REFERENCES runs ON DELETE CASCADE, "
                "kind text NOT NULL CHECK (kind IN ('eval')), PRIMARY KEY (version_pk, run_pk))"
            )
            await conn.execute("CREATE INDEX model_version_runs_run ON model_version_runs (run_pk)")
            applied = await Migrations().apply(url)
            assert await conn.fetchval("SELECT to_regclass('model_version_runs_run')::text")
            return applied
        finally:
            await conn.close()

    # 0025 applies first; later migrations (0026_run_groups, ...) follow it.
    assert asyncio.run(scenario())[0] == "0025_eval_links"


def test_0038_and_0039_wait_for_no_writer(postgres: Any, tmp_path: Path) -> None:
    """0038 adds the purge leases next to `s3_buckets` while the release before purges a
    bucket with its row locked, and 0039 sets `run_values`' autovacuum thresholds (045, D296,
    D300) while writes to it are open: neither waits for them."""
    url = postgres.create(migrated=False)
    before = tmp_path / "before"
    before.mkdir()
    both = tmp_path / "both"
    both.mkdir()
    for path in Migrations().files():
        if int(path.name[:4]) < 38:
            shutil.copy(path, before)
        if int(path.name[:4]) < 40:
            shutil.copy(path, both)
    asyncio.run(Migrations(before).apply(url))

    async def scenario() -> tuple[list[str], list[str]]:
        writer = await asyncpg.connect(url)
        conn = await asyncpg.connect(url)
        try:
            await writer.execute("BEGIN")
            # What the release before holds while it purges a bucket and a run's cells change.
            await writer.execute("LOCK TABLE s3_buckets IN ROW SHARE MODE")
            await writer.execute("LOCK TABLE run_values IN ROW EXCLUSIVE MODE")
            applied = await Migrations(both, lock_timeout=1.0, attempts=1).apply(url)
            await writer.execute("ROLLBACK")
            return await conn.fetchval(
                "SELECT reloptions FROM pg_class WHERE oid = 'run_values'::regclass"
            ), applied
        finally:
            await writer.close()
            await conn.close()

    options, applied = asyncio.run(scenario())
    assert applied == ["0038_s3_bucket_purge_leases", "0039_run_values_autovacuum"]
    assert sorted(options) == [
        "autovacuum_analyze_scale_factor=0.05",
        "autovacuum_vacuum_scale_factor=0.05",
    ]
