"""The S3 service's own role and database, on Flock's PostgreSQL server (047, D304)."""

import base64
import hashlib
import hmac
import secrets
import unicodedata

import asyncpg

from app.api.src import telemetry
from app.api.src.db.migrate import Migrations

log = telemetry.logger(__name__)

NAME = "flock_s3"  # of both
LOCK = Migrations.LOCK + 2


def scram_verifier(password: str, iterations: int = 4096) -> str:
    """What PostgreSQL stores for ``password`` (RFC 5803). Sent in its place, so the password
    never reaches the server's logs."""
    salt = secrets.token_bytes(16)
    normal = unicodedata.normalize("NFKC", password)  # as clients do before they sign in
    salted = hashlib.pbkdf2_hmac("sha256", normal.encode(), salt, iterations)
    client_key = hmac.digest(salted, b"Client Key", "sha256")
    stored = hashlib.sha256(client_key).digest()
    server = hmac.digest(salted, b"Server Key", "sha256")
    salt64, stored64, server64 = (base64.b64encode(b).decode() for b in (salt, stored, server))
    return f"SCRAM-SHA-256${iterations}:{salt64}${stored64}:{server64}"


async def ensure_s3_database(dsn: str, password: str, name: str = NAME) -> bool:
    """Create the role and the database if they're missing, set the role's password, and keep it
    out of the database at ``dsn`` (Flock's). Safe to repeat, on several replicas at once.
    Returns whether it's all in place: what went wrong is logged, for Flock runs without it."""
    try:
        conn = await asyncpg.connect(dsn, timeout=30, command_timeout=60)
    except (OSError, TimeoutError, asyncpg.PostgresError) as e:
        log.error("couldn't connect to set up the S3 service's database", database=name, error=e)
        return False
    try:
        # Freed with the connection.
        await conn.execute("SELECT pg_advisory_lock($1)", LOCK)
        return await _ensure(conn, password, name)
    except asyncpg.InsufficientPrivilegeError as e:
        log.error(
            "Flock's PostgreSQL user can't set up the role and database that the S3 service "
            "needs. Give it CREATEROLE and CREATEDB and start Flock again, or create both "
            "yourself, the database owned by the role",
            database=name,
            error=e,
        )
        return False
    except (OSError, TimeoutError, asyncpg.PostgresError) as e:
        log.error("couldn't set up the S3 service's role and database", database=name, error=e)
        return False
    finally:
        await conn.close(timeout=5)


async def _ensure(conn: asyncpg.Connection, password: str, name: str) -> bool:
    role = await conn.fetchval("SELECT quote_ident($1)", name)
    there = await conn.fetchval("SELECT true FROM pg_roles WHERE rolname = $1", name)
    database = await conn.fetchval("SELECT true FROM pg_database WHERE datname = $1", name)
    # The password every time, rather than find out whether it changed: open connections don't
    # notice.
    verb = "ALTER" if there else "CREATE"
    try:
        await conn.execute(f"{verb} ROLE {role} LOGIN PASSWORD '{scram_verifier(password)}'")
    except asyncpg.InsufficientPrivilegeError:
        if not (there and database):
            raise
        log.warning(  # set up by someone else, as the error for a missing one suggests
            "couldn't set the password of the S3 service's PostgreSQL role: it must be the one "
            "in FLOCK_S3_DB_PASSWORD",
            role=name,
        )
    if not there:
        log.info("PostgreSQL role created", role=name)
    if not database:
        if not await conn.fetchval("SELECT rolsuper FROM pg_roles WHERE rolname = current_user"):
            # Only a member of a role can make a database that it owns.
            await conn.execute(f"GRANT {role} TO CURRENT_USER")
        # template0: nothing can be connected to it, which would fail the copy.
        await conn.execute(f"CREATE DATABASE {role} OWNER {role} TEMPLATE template0")
        log.info("PostgreSQL database created", database=name)
    return await _keep_out(conn, name, role)


async def _keep_out(conn: asyncpg.Connection, name: str, role: str) -> bool:
    """Take CONNECT on this database from ``name`` (``role``, quoted). By default everyone has
    it, through PUBLIC, so it's taken from PUBLIC and given to the others who could connect.
    Only the database's owner can do that; returns whether it's done."""
    can_connect = "SELECT has_database_privilege($1, current_database(), 'CONNECT')"
    if not await conn.fetchval(can_connect, name):
        return True
    database = await conn.fetchval("SELECT quote_ident(current_database())")
    async with conn.transaction():
        others = await conn.fetch(
            "SELECT quote_ident(rolname) FROM pg_roles WHERE rolcanlogin AND NOT rolsuper "
            "AND rolname <> $1 AND has_database_privilege(oid, current_database(), 'CONNECT')",
            name,
        )
        # The owner keeps it either way, but Flock's user may not be the owner.
        keep = ", ".join(["CURRENT_USER", *(quoted for (quoted,) in others)])
        await conn.execute(f"GRANT CONNECT ON DATABASE {database} TO {keep}")
        await conn.execute(f"REVOKE CONNECT ON DATABASE {database} FROM PUBLIC, {role}")
    if await conn.fetchval(can_connect, name):
        log.warning(
            "the S3 service's PostgreSQL role can still connect to Flock's database, which "
            "Flock's user doesn't own: as its owner, revoke CONNECT on it from PUBLIC and grant "
            "it to the roles that need it",
            role=name,
        )
        return False
    return True
