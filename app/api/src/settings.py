import dataclasses
import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Self


@dataclass
class Settings:
    """Server configuration; set each field as the environment variable ``FLOCK_<FIELD>``."""

    database_url: str = field(
        default="postgresql://flock:flock@127.0.0.1:5432/flock",
        doc="PostgreSQL connection URL",
    )
    listen_database_url: str | None = field(
        default=None,
        doc="PostgreSQL URL of the connection that listens for notifications, which must "
        "bypass a pooler such as PgBouncer (default: database_url)",
    )
    files_dir: Path = field(
        default=Path("flock-files"),
        doc="where uploaded run files go with the local backend (and are read from until "
        "migrated, with the s3 backend)",
    )
    files_backend: str = field(
        default="local",
        doc="where run files are kept: local (files_dir, which every replica must mount) or "
        "s3 (files_bucket on the S3 upstream)",
    )
    files_bucket: str | None = field(
        default=None, doc="the bucket on the S3 upstream that the s3 files backend uses"
    )
    migrate_on_startup: bool = field(
        default=True,
        doc="apply pending migrations on startup; when off, refuse to start on an old schema",
    )
    api_public_url: str | None = field(
        default=None, doc="public API base URL for SDK file uploads; request URL when unset"
    )
    web_url: str | None = field(
        default=None,
        doc="public dashboard origin for setup, invitation, reset, Google and GitHub sign-in links",
    )
    jwt_secret: str | None = field(
        default=None, doc="key signing access tokens (default: one generated in the database)"
    )
    access_token_ttl: float = field(default=900.0, doc="seconds an access token is valid")
    refresh_token_ttl: float = field(
        default=30 * 86400.0, doc="seconds a sign-in lasts without being refreshed"
    )
    invite_ttl: float = field(default=7 * 86400.0, doc="seconds an invite link is valid")
    reset_ttl: float = field(default=86400.0, doc="seconds a password reset link is valid")
    device_code_ttl: float = field(
        default=900.0, doc="seconds a `flock login` code waits to be approved"
    )
    cli_session_ttl: float = field(
        default=90 * 86400.0, doc="seconds a command-line sign-in lasts without being used"
    )
    google_client_id: str | None = field(
        default=None, doc="OAuth client id enabling Sign in with Google"
    )
    google_client_secret: str | None = field(default=None, doc="that OAuth client's secret")
    google_redirect_url: str | None = field(
        default=None,
        doc="Google callback URL (default: <web_url, else api_public_url>/api/v1/auth/google/callback)",
    )
    github_client_id: str | None = field(
        default=None,
        doc="OAuth app client id enabling Sign in with GitHub, which anyone may use: a new "
        "account belongs to no organization, and can read and comment on public projects",
    )
    github_client_secret: str | None = field(default=None, doc="that OAuth app's secret")
    github_redirect_url: str | None = field(
        default=None,
        doc="GitHub callback URL (default: <web_url, else api_public_url>/api/v1/auth/github/callback)",
    )
    group_suggestions: bool = field(
        default=False,
        doc="suggest run groups from clusters of similar configs (D219); off by default: "
        "clustering a project's runs blocks the API for as long as it takes",
    )
    gravatar: bool = field(
        default=True,
        doc="fetch new accounts' avatars from Gravatar (sends the SHA-256 of their email)",
    )
    gravatar_url: str = field(
        default="https://gravatar.com/avatar/",
        doc="Gravatar (or a Libravatar-compatible mirror) avatar URL, before the email hash",
    )
    wandb_base_url: str = field(
        default="https://api.wandb.ai",
        doc="W&B API that organization imports read from, unless the import names another",
    )
    hf_endpoint: str = field(
        default="https://huggingface.co",
        doc="the Hugging Face Hub that imports from the web app read from",
    )
    hf_datasets_server: str = field(
        default="https://datasets-server.huggingface.co",
        doc="the Hub's dataset viewer API, which lists a dataset's configs, splits and sizes",
    )
    hf_import_max_bytes: int = field(
        default=50 * 2**30,
        doc="the largest Hugging Face dataset or model the web app imports, in bytes; bigger "
        "ones are refused with the flock command to run instead",
    )
    hf_import_workers: int = field(
        default=4,
        doc="processes converting a Hugging Face dataset at once, and files of a model "
        "uploaded at once, per import",
    )
    openai_api_key: str | None = field(
        default=None,
        doc="OpenAI API key for the run groups assistant (Decisions API); the assistant is off "
        "when unset",
    )
    openai_proposal_model: str = field(
        default="gpt-6.2-sol",
        doc="OpenAI model that proposes groups on the Auto tab of New group (Responses API); "
        "needs the API key",
    )
    crash_timeout: float = field(
        default=600.0, doc="seconds without heartbeats before a running run is marked crashed"
    )
    s3_upstream_endpoint: str | None = field(
        default=None,
        doc="the S3 server (e.g. Ceph RGW) the S3 proxy fronts (required)",
    )
    s3_upstream_region: str = field(default="us-east-1", doc="that S3 server's region")
    s3_upstream_access_key_id: str | None = field(
        default=None,
        doc="the S3 server's access key id, which the proxy signs requests with (required)",
    )
    s3_upstream_secret_access_key: str | None = field(
        default=None, doc="that key's secret (required)"
    )
    s3_bucket_prefix: str = field(
        default="",
        doc="put in front of every bucket name on the S3 server (shortening the names allowed)",
    )
    s3_public_url: str | None = field(
        default=None,
        doc="the S3 proxy's URL as clients reach it, handed out with S3 keys (required)",
    )
    s3_admin_url: str | None = field(
        default=None,
        doc="the S3 proxy's private admin API, which issues and revokes S3 keys (required)",
    )
    s3_admin_token: str | None = field(
        default=None, doc="the bearer token of that admin API (required)"
    )
    s3_db_password: str | None = field(
        default=None,
        doc="password of the PostgreSQL role flock_s3, which owns the S3 proxy's database of the "
        "same name; the API creates both on startup when it's set",
    )
    s3_trash_bucket: str | None = field(
        default=None,
        doc="the bucket on the S3 server deleted datasets wait in (default: <prefix>flock-trash)",
    )
    pool_size: int = field(default=16, doc="maximum number of database connections")
    pool_acquire_timeout: float = field(
        default=10.0,
        doc="seconds a request waits for a database connection before it is answered 503 "
        "(0: no limit)",
    )
    statement_timeout: float = field(
        default=60.0,
        doc="seconds a request's database statement may run before PostgreSQL cancels it "
        "(0: no limit); migrations and background work aren't limited",
    )
    write_connections: int = field(
        default=6,
        doc="most database connections that run logging (wandb file_stream) holds at once, so "
        "a burst of writes leaves the rest to reads; always fewer than pool_size",
    )
    sampled_cache_mb: int = field(
        default=256,
        doc="memory each API replica keeps finished runs' sampled curves in, in MB, so the "
        "Runs page shown again needn't read their series (0: off)",
    )
    contract_delay: float = field(
        default=1800.0,
        doc="seconds every running server must know a contract migration before it is applied",
    )
    cors_origins: list[str] = field(
        default_factory=list, doc="origins allowed to call the API from browsers, comma separated"
    )
    log_level: str = field(default="info", doc="log level")

    def missing(self) -> list[str]:
        """The variables Flock can't run without that aren't set (047, D311)."""
        required = (
            "s3_upstream_endpoint",
            "s3_upstream_access_key_id",
            "s3_upstream_secret_access_key",
            "s3_public_url",
            "s3_admin_url",
            "s3_admin_token",
        )
        return [f"FLOCK_{name.upper()}" for name in required if not getattr(self, name)]

    @classmethod
    def load(
        cls,
        overrides: Mapping[str, str | None] | None = None,
        environ: Mapping[str, str] = os.environ,
    ) -> Self:
        """Settings from ``FLOCK_<FIELD>`` variables, then raw string ``overrides`` on top."""
        values: dict[str, Any] = {}
        defaults = cls()
        for spec in dataclasses.fields(cls):
            raw = (overrides or {}).get(spec.name)
            if raw is None:
                raw = environ.get(f"FLOCK_{spec.name.upper()}")
            if not raw:  # unset, or set to "" (as compose does for optional variables)
                continue
            default = getattr(defaults, spec.name)  # values are coerced to its type
            if isinstance(default, bool):  # bool("false") is True, so parse the words
                if raw.lower() not in ("1", "true", "yes", "on", "0", "false", "no", "off"):
                    raise ValueError(f"{spec.name} must be true or false, got {raw!r}")
                values[spec.name] = raw.lower() in ("1", "true", "yes", "on")
            elif isinstance(default, list):
                values[spec.name] = [item.strip() for item in raw.split(",") if item.strip()]
            elif default is None:
                values[spec.name] = raw
            else:
                values[spec.name] = type(default)(raw)
        return cls(**values)
