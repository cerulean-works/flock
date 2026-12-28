"""Run files (D3, D324): what clients upload next to a run (``wandb-metadata.json``, eval
predictions, ...), in its org's managed bucket ``flock-runs``, as ``<run pk>/<name>``. Only their
bytes are there: PostgreSQL's ``run_files`` lists them.
"""

from __future__ import annotations

from pathlib import PurePosixPath
from typing import TYPE_CHECKING, ClassVar

import httpx

from app.api.src.core.errors import BadGateway, Conflict, Invalid, NotFound

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator

    from app.api.src.core.store import Org, Store


class RunFiles:
    """The bytes of run files. ``names`` are checked relative paths (``Store.file_parts``)."""

    CHUNK: ClassVar[int] = 1 << 16

    def __init__(self, store: Store) -> None:
        self.store = store

    @staticmethod
    def key(run_pk: int, name: str) -> str:
        # As a path, so `a//b` and `./a/b` stay the one file `a/b`.
        return f"{run_pk}/{PurePosixPath(name)}"

    async def _bucket(self, org_pk: int) -> str | None:
        return await self.store.db.fetchval(
            "SELECT upstream_name FROM s3_buckets "
            "WHERE org_pk = $1 AND managed = 'runs' AND deleted_at IS NULL",
            org_pk,
        )

    async def put(self, org: Org, run_pk: int, name: str, data: bytes) -> None:
        s3 = self.store.s3
        bucket = await self._bucket(org.pk)
        if bucket is None:
            try:
                bucket = (await s3.ensure_managed(org, "runs")).upstream_name
            except (Conflict, Invalid) as e:
                raise BadGateway(f"The {s3.RUNS} bucket couldn't be created. {e}") from None
        try:
            await s3.call(s3.upstream.put_object(bucket, self.key(run_pk, name), data))
        except NotFound as e:  # the bucket, not the run: the client should try again
            raise BadGateway(str(e)) from None

    async def get(
        self, org: Org, run_pk: int, name: str
    ) -> tuple[AsyncGenerator[bytes], int] | None:
        """A file's bytes as chunks, with its size; None if there's no such file."""
        bucket = await self._bucket(org.pk)
        if bucket is None:
            return None
        s3 = self.store.s3
        response = await s3.call(s3.upstream.get_object(bucket, self.key(run_pk, name)))
        if response is None:
            return None

        async def chunks() -> AsyncGenerator[bytes]:
            try:
                yield b""
                async for chunk in response.aiter_bytes(self.CHUNK):
                    yield chunk
            except httpx.HTTPError as e:
                raise BadGateway(f"the S3 server stopped answering: {e}") from None
            finally:
                await response.aclose()

        # Started here, as only a started generator runs its `finally`: whoever closes or drops
        # it unread still gives the connection back.
        started = chunks()
        await anext(started)
        return started, int(response.headers.get("content-length", 0))

    async def delete(self, org_pk: int, run_pk: int) -> None:
        """Remove every file of a run. Nothing to do once the bucket is gone, as when its org is
        deleted."""
        bucket = await self._bucket(org_pk)
        if bucket is None:
            return
        s3 = self.store.s3
        while True:  # listed from the start each time: the page before is gone
            try:
                page = await s3.call(s3.upstream.list_objects(bucket, f"{run_pk}/"))
                if not page.objects:
                    return
                await s3.call(s3.upstream.delete_keys(bucket, [o.key for o in page.objects]))
            except NotFound:
                return
