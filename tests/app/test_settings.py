import asyncio
import dataclasses
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from app.api.src.core.store import Store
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


def test_the_api_image_has_every_eval_module_the_api_imports() -> None:
    """The image copies them by name, and one left out stops the API from starting."""
    # In a process of its own: this one has loaded other tests' modules.
    script = (
        "import sys, app.api.app; print(*(m for m in sys.modules if m.startswith('flock.eval.')))"
    )
    loaded = subprocess.run([sys.executable, "-c", script], capture_output=True, check=True)
    imported = {f"{name.replace('.', '/')}.py" for name in loaded.stdout.decode().split()}
    assert "flock/eval/diff.py" in imported

    dockerfile = Path("app/api/Dockerfile").read_text().split()
    sent = Path("app/api/Dockerfile.dockerignore").read_text().split()
    assert imported <= set(dockerfile)
    assert {f"!{path}" for path in imported} <= set(sent)


REQUIRED = {
    "FLOCK_S3_UPSTREAM_ENDPOINT": "http://s3.test",
    "FLOCK_S3_UPSTREAM_ACCESS_KEY_ID": "key",
    "FLOCK_S3_UPSTREAM_SECRET_ACCESS_KEY": "secret",
    "FLOCK_S3_PUBLIC_URL": "http://proxy.test",
    "FLOCK_S3_ADMIN_URL": "http://admin.test",
    "FLOCK_S3_ADMIN_TOKEN": "token",
}


def test_flock_does_not_start_without_s3() -> None:
    """The error names every setting that's missing (047, D311), before anything else happens:
    there's no database at this URL."""

    def start(**environ: str) -> str:
        environ["FLOCK_DATABASE_URL"] = "postgresql://flock@127.0.0.1:1/flock"
        settings = Settings.load(environ=environ)
        with pytest.raises(Exception) as failed:
            asyncio.run(Store(settings).open())
        return str(failed.value)

    assert all(name in start() for name in REQUIRED)
    for name in REQUIRED:
        others = {k: v for k, v in REQUIRED.items() if k != name}
        said = start(**others)
        assert said == f"Flock needs S3 storage (D311): set {name}"
        assert start(**others, **{name: ""}) == said  # as Compose passes unset ones
    assert "D311" not in start(**REQUIRED)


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
    # Every API option is configurable; the DB is provided by the stack. The
    # S3 proxy's pool is the proxy's alone (D143).
    assert set(api_env) == {f"FLOCK_{field.name.upper()}" for field in dataclasses.fields(Settings)}
    assert settings.pool_size == (8 if configured else Settings.pool_size)
    assert settings.gravatar is (not configured)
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
            "FLOCK_CANOPY_BURN_PROJECT": "",
            "FLOCK_CANOPY_BURN_TOKEN": "",
            "FLOCK_LOG_LEVEL": "",
            "FLOCK_LOG_FORMAT": "",
        }
        assert all("ports" not in service for service in services.values())
    else:
        assert services["api"]["ports"][0]["published"] == "8080"


@pytest.mark.parametrize("compose", ["app/compose.yaml", "app/api/compose.dev.yaml"])
def test_compose_s3_proxy_service(compose: str) -> None:
    """The proxy, its admin API and a small S3 server run by default (047, D311), so Flock
    starts with no settings. The proxy and the admin API use a database of their own (D304),
    and only the API and the admin API have the admin token."""
    if not shutil.which("docker"):
        pytest.skip("Docker Compose is needed to validate deployment configuration")
    root = Path(__file__).resolve().parents[2]
    env = {k: v for k, v in os.environ.items() if not k.startswith(("FLOCK_", "POSTGRES_"))}
    command = ["docker", "compose", "--env-file", os.devnull, "-f", str(root / compose)]
    done = subprocess.run(
        [*command, "config", "--format", "json"],
        env=env, capture_output=True, text=True, check=True, timeout=30,
    )  # fmt: skip
    services = json.loads(done.stdout)["services"]
    api = Settings.load(environ=services["api"]["environment"])
    assert api.missing() == []

    proxy, admin = services["flock-s3"], services["flock-s3-admin"]
    # The Rust proxy's image (D270).
    for service in (proxy, admin):
        assert service["image"] == "flock-s3:latest"
        assert service["build"]["context"] == str(root)
        assert service["build"]["dockerfile"] == "app/s3-proxy/Dockerfile"
        assert service["environment"]["FLOCK_S3_DATABASE_URL"] == (
            f"postgresql://flock_s3:{api.s3_db_password}@postgres:5432/flock_s3"
        )
        assert "FLOCK_DATABASE_URL" not in service["environment"]
    assert proxy["command"] == ["--workers", "4"]
    assert proxy["healthcheck"]["test"] == ["CMD", "/usr/local/bin/flock-s3-proxy", "healthcheck"]
    assert "FLOCK_S3_ADMIN_TOKEN" not in proxy["environment"]
    fronted = Settings.load(environ=proxy["environment"])
    assert fronted.s3_upstream_endpoint == api.s3_upstream_endpoint
    assert fronted.s3_upstream_secret_access_key == api.s3_upstream_secret_access_key

    assert admin["command"] == ["admin"]
    assert "ports" not in admin
    assert admin["environment"]["FLOCK_S3_ADMIN_TOKEN"] == api.s3_admin_token
    assert api.s3_admin_url == "http://flock-s3-admin:8091"


def test_swarm_s3_proxies_run_the_rust_image() -> None:
    """Both proxy services of the stack run ``flock-s3`` (D270), with the binary's own health
    check and room for many connections, and the edge proxy drains for 5 seconds on 6 threads by
    default (D271, D272, D274)."""
    if not shutil.which("docker"):
        pytest.skip("Docker Compose is needed to validate deployment configuration")
    root = Path(__file__).resolve().parents[2]
    env = {k: v for k, v in os.environ.items() if not k.startswith(("FLOCK_", "POSTGRES_"))}
    env |= {"FLOCK_POSTGRES_VOLUME": "postgres-data"}
    env |= {"FLOCK_S3_DB_PASSWORD": "pw", "FLOCK_S3_ADMIN_TOKEN": "token"}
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
