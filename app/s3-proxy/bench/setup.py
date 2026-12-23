"""Set up a benchmark of the S3 proxy: a throwaway PostgreSQL, filled through the proxy's admin
API with a key and one bucket, mapped to a new upstream bucket ``flock-bench-…``.

    uv run --no-sync python app/s3-proxy/bench/setup.py up      # prints the bench env as JSON
    uv run --no-sync python app/s3-proxy/bench/setup.py down    # empties and deletes the bucket

Reads the upstream from FLOCK_S3_UPSTREAM_{ENDPOINT,ACCESS_KEY_ID,SECRET_ACCESS_KEY}.
"""

import json
import os
import secrets
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import boto3
import httpx
from botocore.config import Config

STATE = Path(os.environ.get("FLOCK_BENCH_STATE", "/tmp/flock-s3-bench.json"))
CONTAINER = "flock-s3-bench-pg"
PORT = 55610
ADMIN_PORT = 18091
PROXY = Path(__file__).resolve().parents[1] / "target/release/flock-s3-proxy"


def upstream() -> Any:
    return boto3.client(
        "s3",
        endpoint_url=os.environ["FLOCK_S3_UPSTREAM_ENDPOINT"],
        aws_access_key_id=os.environ["FLOCK_S3_UPSTREAM_ACCESS_KEY_ID"],
        aws_secret_access_key=os.environ["FLOCK_S3_UPSTREAM_SECRET_ACCESS_KEY"],
        region_name="us-east-1",
        config=Config(s3={"addressing_style": "path"}),
    )


def seed(url: str, upstream_name: str) -> dict:
    token = secrets.token_hex(16)
    env = {
        "FLOCK_S3_DATABASE_URL": url,
        "FLOCK_S3_ADMIN_TOKEN": token,
        "FLOCK_S3_ADMIN_PORT": str(ADMIN_PORT),
        "FLOCK_S3_HOST": "127.0.0.1",
    }
    admin = subprocess.Popen([PROXY, "admin"], env=env)  # it waits for the database
    try:
        client = httpx.Client(
            base_url=f"http://127.0.0.1:{ADMIN_PORT}", headers={"authorization": f"Bearer {token}"}
        )
        for _ in range(150):
            try:
                if client.get("/healthz").is_success:
                    break
            except httpx.HTTPError:
                pass
            time.sleep(0.2)
        bucket = {"name": "bench", "upstream_name": upstream_name, "created_at": time.time()}
        tenant = {
            "tenant": "bench",
            "version": 1,
            "key_max_ttl": None,
            "principals": ["bench"],
            "buckets": [bucket],
            "grants": [],
        }
        key = {
            "tenant": "bench",
            "principal": "bench",
            "name": "bench",
            "read_only": False,
            "expires_at": None,
        }
        client.put("/v1/key-secret", json={"secret": secrets.token_hex(16)}).raise_for_status()
        client.put("/v1/tenant", json=tenant).raise_for_status()
        made = client.post("/v1/keys", json=key).raise_for_status().json()
        client.post("/v1/ready").raise_for_status()
        return {k: made[k] for k in ("access_key_id", "secret_access_key")}
    finally:
        admin.terminate()
        admin.wait()


def up() -> None:
    subprocess.run(["docker", "rm", "-f", CONTAINER], check=False, capture_output=True)
    subprocess.run(
        ["docker", "run", "-d", "--name", CONTAINER, "-e", "POSTGRES_PASSWORD=bench",
         "-p", f"127.0.0.1:{PORT}:5432", "--tmpfs", "/var/lib/postgresql", "postgres:19",
         "-c", "fsync=off", "-c", "max_connections=200"],
        check=True, capture_output=True,
    )  # fmt: skip
    url = f"postgresql://postgres:bench@127.0.0.1:{PORT}/postgres"
    name = f"flock-bench-{secrets.token_hex(4)}"
    key = seed(url, name)  # before the bucket, so a failure leaves nothing upstream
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
