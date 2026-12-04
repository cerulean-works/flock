"""Set up a benchmark of the S3 proxies: a throwaway PostgreSQL with Flock's migrations, an org
with one member, an S3 key and one bucket, mapped to a new upstream bucket ``flock-bench-…``.

    uv run --no-sync python app/s3-proxy/bench/setup.py up      # prints the bench env as JSON
    uv run --no-sync python app/s3-proxy/bench/setup.py down    # empties and deletes the bucket

Reads the upstream from FLOCK_S3_UPSTREAM_{ENDPOINT,ACCESS_KEY_ID,SECRET_ACCESS_KEY}.
"""

import asyncio
import json
import os
import secrets
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import asyncpg
import boto3
from botocore.config import Config

from app.api.src import s3_credentials
from app.api.src.db.migrate import Migrations

STATE = Path(os.environ.get("FLOCK_BENCH_STATE", "/tmp/flock-s3-bench.json"))
CONTAINER = "flock-s3-bench-pg"
PORT = 55610


def upstream() -> Any:
    return boto3.client(
        "s3",
        endpoint_url=os.environ["FLOCK_S3_UPSTREAM_ENDPOINT"],
        aws_access_key_id=os.environ["FLOCK_S3_UPSTREAM_ACCESS_KEY_ID"],
        aws_secret_access_key=os.environ["FLOCK_S3_UPSTREAM_SECRET_ACCESS_KEY"],
        region_name="us-east-1",
        config=Config(s3={"addressing_style": "path"}),
    )


async def seed(url: str, upstream_name: str) -> dict:
    await Migrations().apply(url)
    conn = await asyncpg.connect(url)
    try:
        org = await conn.fetchval(
            "INSERT INTO orgs (name, display_name, created_at, updated_at) "
            "VALUES ('bench', 'bench', now(), now()) "
            "RETURNING pk"
        )
        user = await conn.fetchval(
            "INSERT INTO users (email, name, created_at) VALUES ('bench@bench.test', 'bench', "
            "now()) RETURNING pk"
        )
        await conn.execute(
            "INSERT INTO memberships (user_pk, org_pk, role, created_at) VALUES ($1, $2, 'member', now())",
            user,
            org,
        )
        await conn.execute(
            "INSERT INTO s3_buckets (org_pk, name, upstream_name, created_at) "
            "VALUES ($1, 'bench', $2, now())",
            org,
            upstream_name,
        )
        akid = s3_credentials.new_access_key_id()
        await conn.execute(
            "INSERT INTO s3_keys (access_key_id, user_pk, org_pk, name, read_only, created_at) "
            "VALUES ($1, $2, $3, 'bench', false, now())",
            akid,
            user,
            org,
        )
        server = await conn.fetchval("SELECT value FROM meta WHERE key = 's3_key_secret'")
        return {"access_key_id": akid, "secret_access_key": s3_credentials.secret_for(server, akid)}
    finally:
        await conn.close()


def up() -> None:
    subprocess.run(["docker", "rm", "-f", CONTAINER], check=False, capture_output=True)
    subprocess.run(
        ["docker", "run", "-d", "--name", CONTAINER, "-e", "POSTGRES_PASSWORD=bench",
         "-p", f"127.0.0.1:{PORT}:5432", "--tmpfs", "/var/lib/postgresql", "postgres:18",
         "-c", "fsync=off", "-c", "max_connections=200"],
        check=True, capture_output=True,
    )  # fmt: skip
    url = f"postgresql://postgres:bench@127.0.0.1:{PORT}/postgres"

    async def ready() -> None:
        await (await asyncpg.connect(url)).close()

    for _ in range(150):
        try:
            asyncio.run(ready())
            break
        except OSError, asyncpg.PostgresError:
            time.sleep(0.2)
    name = f"flock-bench-{secrets.token_hex(4)}"
    key = asyncio.run(seed(url, name))  # before the bucket, so a failure leaves nothing upstream
    upstream().create_bucket(Bucket=name)
    state = {"database_url": url, "upstream_bucket": name, "bucket": "bench", **key}
    STATE.write_text(json.dumps(state))
    STATE.chmod(0o600)
    print(json.dumps({k: v for k, v in state.items() if k != "secret_access_key"}))


def down() -> None:
    state = json.loads(STATE.read_text())
    client = upstream()
    name = state["upstream_bucket"]
    assert name.startswith("flock-bench-"), name
    for upload in client.list_multipart_uploads(Bucket=name).get("Uploads", []):
        client.abort_multipart_upload(Bucket=name, Key=upload["Key"], UploadId=upload["UploadId"])
    for page in client.get_paginator("list_objects_v2").paginate(Bucket=name):
        objects = [{"Key": o["Key"]} for o in page.get("Contents", [])]
        if objects:
            client.delete_objects(Bucket=name, Delete={"Objects": objects, "Quiet": True})
    client.delete_bucket(Bucket=name)
    subprocess.run(["docker", "rm", "-f", CONTAINER], check=False, capture_output=True)
    STATE.unlink()
    print(f"removed {name} and the database")


if __name__ == "__main__":
    {"up": up, "down": down}[sys.argv[1]]()
