"""Session timeouts that a transaction may need lifted (045, D299)."""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import asyncpg


async def lift_idle_timeout(conn: asyncpg.Connection) -> None:
    """Lift PostgreSQL's ``idle_in_transaction_session_timeout`` until ``conn``'s transaction
    ends (D299), for a transaction that holds a lock while the S3 server copies or deletes
    objects: dataset and model moves to and from the trash, and a model upload's commit
    checks. Anything else that waits on the S3 server does it with no transaction open."""
    await conn.execute("SET LOCAL idle_in_transaction_session_timeout = 0")
