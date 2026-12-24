"""Comments on a project's plots and tables (053): threads, each about an element of a page and a
point on it.

Who may read or write is the routes' business. Here, every statement names the project, so a
thread's id is worth nothing in another project.
"""

from typing import TYPE_CHECKING, Any

import orjson

from app.api.src import telemetry
from app.api.src.core.errors import Conflict, Forbidden, NotFound, TooManyAttempts

if TYPE_CHECKING:
    import asyncpg

    from app.api.src.core.accounts import User
    from app.api.src.core.store import Project, Store

log = telemetry.logger(__name__)

# What one account may write: (seconds, comments of a member, comments of anyone else).
RATES = ((60, 20, 5), (86400, 300, 50))
# The most threads a page answers with (open ones first, then the newest), and comments a thread holds.
MAX_THREADS = 500
MAX_COMMENTS = 200

# Whether a thread's page is there: threads of a deleted run's or group's page are listed with
# the project's runs, since nobody can open theirs.
_PAGE_EXISTS = """(
    t.page = 'runs'
    OR EXISTS (SELECT FROM runs r WHERE r.project_pk = t.project_pk
        AND r.pk = t.run_pk AND t.page LIKE 'run/%' AND r.deleted_at IS NULL)
    OR EXISTS (SELECT FROM run_groups g WHERE g.project_pk = t.project_pk
        AND t.page = 'group/' || g.pk)
)"""

_THREADS = f"""
    SELECT t.pk, t.page, t.element, t.point::text, t.created_by, t.resolved_at IS NOT NULL,
        coalesce(r.display_name, r.name, t.run_name),
        NOT {_PAGE_EXISTS} OR (t.run_pk IS NOT NULL AND r.pk IS NULL)
    FROM comment_threads t
    LEFT JOIN runs r ON r.project_pk = t.project_pk AND r.pk = t.run_pk AND r.deleted_at IS NULL
    WHERE t.project_pk = $1 AND CASE WHEN {_PAGE_EXISTS} THEN t.page ELSE 'runs' END = $2
    ORDER BY t.resolved_at IS NOT NULL, t.pk DESC LIMIT {MAX_THREADS}
"""


class Comments:
    def __init__(self, store: Store) -> None:
        self.store = store

    async def threads(
        self, project: Project, page: str, viewer: User | None
    ) -> list[dict[str, Any]]:
        """The threads of a page, open ones first, then the newest, with what ``viewer`` may do with each."""
        admin = self.store.accounts.role(viewer, project.org) == "admin"
        me = viewer.pk if viewer is not None else None
        records = await self.store.db.fetch(_THREADS, project.pk, page)
        comments = await self.store.db.fetch(
            "SELECT thread_pk, pk, author_pk, body, extract(epoch FROM created_at)::float8 "
            "FROM comments WHERE thread_pk = ANY($1) ORDER BY pk",
            [record[0] for record in records],
        )
        # Never with an email address: anyone may read a public project's comments.
        authors = await self.store.accounts.briefs((c[2] for c in comments), public=True)
        by_thread: dict[int, list[dict[str, Any]]] = {}
        for thread, pk, author, body, created_at in comments:
            by_thread.setdefault(thread, []).append(
                {
                    "id": pk,
                    "author": authors.get(author),
                    "body": body,
                    "created_at": created_at,
                    "can_delete": admin or (me is not None and author == me),
                }
            )
        return [
            {
                "id": pk,
                "anchor": {
                    "page": at,
                    "element": element,
                    "point": orjson.loads(point) if point is not None else None,
                },
                "run_name": run_name,
                "detached": detached,
                "resolved": resolved,
                "can_resolve": admin or (me is not None and created_by == me),
                "comments": by_thread[pk],
            }
            for pk, at, element, point, created_by, resolved, run_name, detached in records
            if pk in by_thread  # else its last comment was deleted between the two reads
        ]

    async def create(
        self,
        project: Project,
        author: User,
        page: str,
        element: str,
        point: dict[str, Any] | None,
        body: str,
    ) -> int:
        """Start a thread; returns its id."""
        run = page[4:] if page.startswith("run/") else (point or {}).get("run")
        async with self.store.db.pool.acquire() as conn, conn.transaction():
            await self._check_rate(conn, project, author)
            run_pk = run_name = None
            if run is not None:
                found = await conn.fetchrow(
                    "SELECT pk, coalesce(display_name, name) FROM runs "
                    "WHERE project_pk = $1 AND name = $2 AND deleted_at IS NULL",
                    project.pk,
                    run,
                )
                if found is None:
                    raise NotFound(f"run {run} not found")
                run_pk, run_name = found
            thread = await conn.fetchval(
                "INSERT INTO comment_threads "
                "(project_pk, page, element, point, run_pk, run_name, created_by) "
                f"SELECT t.*, $6, $7 FROM (SELECT $1::bigint AS project_pk, $2::text AS page, "
                f"$3::text AS element, $4::jsonb AS point, $5::bigint AS run_pk) t WHERE {_PAGE_EXISTS} RETURNING pk",
                project.pk,
                page,
                element,
                orjson.dumps(point).decode() if point is not None else None,
                run_pk,
                run_name,
                author.pk,
            )
            if thread is None:
                raise NotFound(f"page {page} not found")
            comment = await self._insert(conn, thread, author, body)
        log.info("comment thread started", **self._about(project, author, thread), comment=comment)
        return thread

    async def reply(self, project: Project, thread: int, author: User, body: str) -> None:
        async with self.store.db.pool.acquire() as conn, conn.transaction():
            await self._check_rate(conn, project, author)
            await self._lock(conn, project, thread)
            count = await conn.fetchval(
                "SELECT count(*) FROM comments WHERE thread_pk = $1", thread
            )
            if count >= MAX_COMMENTS:
                raise Conflict(f"a thread holds at most {MAX_COMMENTS} comments")
            comment = await self._insert(conn, thread, author, body)
        log.info("comment added", **self._about(project, author, thread), comment=comment)

    async def resolve(self, project: Project, thread: int, user: User, resolved: bool) -> None:
        """Resolve a thread or open it again: its author and the org's admins."""
        async with self.store.db.pool.acquire() as conn, conn.transaction():
            created_by = await self._lock(conn, project, thread)
            self._check_author(project, user, created_by)
            await conn.execute(
                "UPDATE comment_threads SET resolved_at = CASE WHEN $2 THEN now() END, "
                "resolved_by = CASE WHEN $2 THEN $3::bigint END WHERE pk = $1",
                thread,
                resolved,
                user.pk,
            )
        log.info(
            "comment thread state changed", **self._about(project, user, thread), resolved=resolved
        )

    async def delete(self, project: Project, thread: int, comment: int, user: User) -> None:
        """Delete a comment: its author and the org's admins. The last one takes its thread."""
        async with self.store.db.pool.acquire() as conn, conn.transaction():
            await self._lock(conn, project, thread)
            record = await conn.fetchrow(
                "SELECT author_pk FROM comments WHERE pk = $1 AND thread_pk = $2", comment, thread
            )
            if record is None:
                raise NotFound(f"comment {comment} not found")
            self._check_author(project, user, record["author_pk"])
            await conn.execute("DELETE FROM comments WHERE pk = $1", comment)
            await conn.execute(
                "DELETE FROM comment_threads t WHERE pk = $1 "
                "AND NOT EXISTS (SELECT FROM comments WHERE thread_pk = t.pk)",
                thread,
            )
        author = record["author_pk"]
        log.info(
            "comment deleted", **self._about(project, user, thread), comment=comment, author=author
        )

    # ------------------------------------------------------------------

    @staticmethod
    def _about(project: Project, user: User, thread: int) -> dict[str, Any]:
        """The fields of a change's log line, written once it is committed; never what a comment
        says."""
        return {
            "org": project.entity,
            "project": project.name,
            "user": user.pk,
            "thread": thread,
        }

    @staticmethod
    async def _lock(conn: asyncpg.Connection, project: Project, thread: int) -> int | None:
        """Hold a thread of ``project`` while it changes; returns who started it."""
        record = await conn.fetchrow(
            "SELECT created_by FROM comment_threads WHERE pk = $1 AND project_pk = $2 FOR UPDATE",
            thread,
            project.pk,
        )
        if record is None:
            raise NotFound(f"thread {thread} not found")
        return record["created_by"]

    def _check_author(self, project: Project, user: User, author: int | None) -> None:
        if author != user.pk and self.store.accounts.role(user, project.org) != "admin":
            raise Forbidden(f"only its author and admins of {project.entity} can do this")

    @staticmethod
    async def _insert(conn: asyncpg.Connection, thread: int, author: User, body: str) -> int:
        return await conn.fetchval(
            "INSERT INTO comments (thread_pk, author_pk, body) VALUES ($1, $2, $3) RETURNING pk",
            thread,
            author.pk,
            body,
        )

    async def _check_rate(self, conn: asyncpg.Connection, project: Project, author: User) -> None:
        """Count a comment being written, or refuse it. Counted in the database, so it holds across
        replicas; the account's row is locked, so it holds for comments sent at once; and apart from
        the comments, so deleting them gives nothing back."""
        outsider = self.store.accounts.role(author, project.org) is None
        await conn.execute("SELECT FROM users WHERE pk = $1 FOR NO KEY UPDATE", author.pk)
        for seconds, member, other in RATES:
            written = await conn.fetchval(
                "SELECT count(*) FROM comment_writes WHERE user_pk = $1 "
                "AND at > now() - make_interval(secs => $2)",
                author.pk,
                seconds,
            )
            if written >= (other if outsider else member):
                raise TooManyAttempts("you're commenting too fast: try again later")
        await conn.execute(
            "DELETE FROM comment_writes WHERE user_pk = $1 AND at < now() - interval '1 day'",
            author.pk,
        )
        await conn.execute("INSERT INTO comment_writes (user_pk) VALUES ($1)", author.pk)
