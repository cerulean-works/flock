import dataclasses
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from app.api.src.settings import Settings


def test_settings_read_canonical_urls_and_explicit_overrides() -> None:
    settings = Settings.load(
        {"web_url": "https://dashboard.example.com"},
        environ={
            "FLOCK_WEB_URL": "https://other.example.com",
            "FLOCK_API_PUBLIC_URL": "https://api.example.com",
            "FLOCK_POOL_SIZE": "8",
            "FLOCK_GRAVATAR": "false",
            "FLOCK_CORS_ORIGINS": " https://one.example.com, ,https://two.example.com ",
        },
    )
    assert settings.web_url == "https://dashboard.example.com"
    assert settings.api_public_url == "https://api.example.com"
    assert settings.pool_size == 8
    assert settings.gravatar is False
    assert settings.cors_origins == ["https://one.example.com", "https://two.example.com"]


@pytest.mark.parametrize("compose", ["app/compose.yaml", "app/api/compose.dev.yaml"])
@pytest.mark.parametrize("configured", [False, True])
def test_compose_configuration(compose: str, configured: bool) -> None:
    if not shutil.which("docker"):
        pytest.skip("Docker Compose is needed to validate deployment configuration")
    root = Path(__file__).resolve().parents[2]
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(("FLOCK_", "POSTGRES_", "APP_", "UI_"))
    }
    if configured:
        env.update(
            FLOCK_WEB_URL="https://dashboard.example.com",
            FLOCK_API_PUBLIC_URL="https://api.example.com",
            FLOCK_API_URL="http://private-api:8080",
            FLOCK_VERSION="test-release",
            FLOCK_POOL_SIZE="8",
            FLOCK_GRAVATAR="false",
            FLOCK_TIMESCALE_MERGE_REFRESH="true",
            FLOCK_TIMESCALE_ROLLUPS="true",
            POSTGRES_PASSWORD="test-database-password",
        )
    result = subprocess.run(
        [
            "docker",
            "compose",
            "--env-file",
            os.devnull,
            "-f",
            str(root / compose),
            "config",
            "--format",
            "json",
        ],
        env=env,
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
    )
    services = json.loads(result.stdout)["services"]
    assert "flock-api" in services["api"]["networks"]["default"]["aliases"]
    api_env = services["api"]["environment"]
    settings = Settings.load(environ=api_env)
    # Every API option is configurable; DB and files are provided by the stack/image. The
    # S3 proxy's pool is the proxy's alone (D143).
    assert set(api_env) == {
        f"FLOCK_{field.name.upper()}"
        for field in dataclasses.fields(Settings)
        if field.name not in ("files_dir", "s3_pool_size")
    }
    assert settings.pool_size == (8 if configured else Settings.pool_size)
    assert settings.gravatar is (not configured)
    assert settings.timescale_merge_refresh is configured
    assert settings.timescale_rollups is configured
    password = "test-database-password" if configured else "flock"
    assert services["postgres"]["environment"]["POSTGRES_PASSWORD"] == password
    assert settings.database_url == f"postgresql://flock:{password}@postgres:5432/flock"
    version = "test-release" if configured else "latest"
    assert services["api"]["image"] == f"flock-api:{version}"
    web_url = (
        "https://dashboard.example.com"
        if configured
        else "http://localhost:5173"
        if "dev" in compose
        else "http://localhost:3000"
    )
    assert settings.web_url == web_url
    assert settings.api_public_url == (
        "https://api.example.com" if configured else "http://localhost:8080"
    )
    if "ui" in services:
        ui = services["ui"]
        assert ui["image"] == f"flock-ui:{version}"
        assert ui["build"]["args"] == {"FLOCK_WEB_URL": web_url}
        assert ui["environment"] == {
            "FLOCK_API_URL": "http://private-api:8080" if configured else "http://flock-api:8080",
            "FLOCK_API_PUBLIC_URL": settings.api_public_url,
            # Home's cluster cell and Canopy's wallet, off unless Canopy is configured.
            "FLOCK_CANOPY_URL": "",
            "FLOCK_CANOPY_PUBLIC_URL": "",
            "FLOCK_CANOPY_ACCESS_ID": "",
            "FLOCK_CANOPY_ACCESS_SECRET": "",
            "FLOCK_CANOPY_BURN_PROJECT": "",
            "FLOCK_CANOPY_BURN_TOKEN": "",
        }
        assert all("ports" not in service for service in services.values())
    else:
        assert services["api"]["ports"][0]["published"] == "8080"


@pytest.mark.parametrize("compose", ["app/compose.yaml", "app/api/compose.dev.yaml"])
def test_compose_s3_proxy_service(compose: str) -> None:
    """The S3 proxy is a service of its own under the ``s3`` profile, reading the S3 settings
    and the API's database."""
    if not shutil.which("docker"):
        pytest.skip("Docker Compose is needed to validate deployment configuration")
    root = Path(__file__).resolve().parents[2]
    env = {k: v for k, v in os.environ.items() if not k.startswith(("FLOCK_", "POSTGRES_"))}
    env["FLOCK_S3_UPSTREAM_ENDPOINT"] = "https://ceph.example.com"
    command = ["docker", "compose", "--env-file", os.devnull, "-f", str(root / compose)]

    def services(*args: str) -> dict:
        config = [*command, *args, "config", "--format", "json"]
        done = subprocess.run(
            config, env=env, capture_output=True, text=True, check=True, timeout=30
        )
        return json.loads(done.stdout)["services"]

    assert "flock-s3" not in services()
    profiled = services("--profile", "s3")
    assert "s3" not in profiled
    proxy = profiled["flock-s3"]
    # The Rust proxy's image (D270), built from the repository so it knows the migrations.
    assert proxy["image"] == "flock-s3:latest"
    assert proxy["build"]["context"] == str(root)
    assert proxy["build"]["dockerfile"] == "app/s3-proxy/Dockerfile"
    assert proxy["command"] == ["--workers", "4"]
    assert proxy["healthcheck"]["test"] == ["CMD", "/usr/local/bin/flock-s3-proxy", "healthcheck"]
    s3_settings = {
        f"FLOCK_{field.name.upper()}"
        for field in dataclasses.fields(Settings)
        if field.name.startswith("s3_")
    }
    assert s3_settings <= set(proxy["environment"])
    settings = Settings.load(environ=proxy["environment"])
    assert settings.s3_upstream_endpoint == "https://ceph.example.com"
    assert settings.database_url == profiled["api"]["environment"]["FLOCK_DATABASE_URL"]


def test_swarm_s3_proxies_run_the_rust_image() -> None:
    """Both proxy services of the stack run ``flock-s3`` (D270), with the binary's own health
    check and room for many connections, and the edge proxy drains for 5 seconds on 6 threads by
    default (D271, D272, D274)."""
    if not shutil.which("docker"):
        pytest.skip("Docker Compose is needed to validate deployment configuration")
    root = Path(__file__).resolve().parents[2]
    env = {k: v for k, v in os.environ.items() if not k.startswith(("FLOCK_", "POSTGRES_"))}
    env |= {"FLOCK_POSTGRES_VOLUME": "postgres-data", "FLOCK_FILES_VOLUME": "files"}
    config = [
        "docker",
        "compose",
        "--env-file",
        os.devnull,
        "-f",
        str(root / "app/compose.swarm.yaml"),
    ]
    done = subprocess.run(
        [*config, "config", "--format", "json"],
        env=env,
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
    )
    services = json.loads(done.stdout)["services"]
    check = ["CMD", "/usr/local/bin/flock-s3-proxy", "healthcheck"]
    for name in ("flock-s3", "flock-s3-edge"):
        assert services[name]["image"] == "ghcr.io/cerulean-works/flock-s3:main"
        assert services[name]["healthcheck"]["test"] == check
    assert services["flock-s3"]["command"] == ["--workers", "4"]
    assert services["flock-s3-edge"]["command"] == ["--workers", "6", "--drain", "5"]
    # One process holds every connection, so both get far more than the default 1024 files (D274).
    for name in ("flock-s3", "flock-s3-edge"):
        assert services[name]["ulimits"]["nofile"] == {"soft": 1048576, "hard": 1048576}
        for setting in ("FLOCK_S3_ACCESS_LOG", "FLOCK_S3_STATS_SECONDS", "FLOCK_S3_SLOW_SECONDS"):
            assert setting in services[name]["environment"]
    # The edge Traefik logs failed and slow answers, its own 404s and 503s included.
    traefik = services["flock-s3-edge-traefik"]["command"]
    assert "--accesslog=true" in traefik
    assert "--accesslog.filters.statuscodes=400-599" in traefik
    # The edge Traefik waits 3 seconds for a busy proxy's /healthz before counting it down (D287).
    labels = services["flock-s3-edge"]["labels"]
    assert labels["traefik.http.services.flock-s3-edge.loadbalancer.healthcheck.timeout"] == "3s"
    # The API keeps its own image.
    assert services["api"]["image"] == "ghcr.io/cerulean-works/flock-api:main"
