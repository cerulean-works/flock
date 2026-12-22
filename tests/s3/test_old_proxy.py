"""The proxy of the release before this one, which reads Flock's database (047, sections 5 and
7), and this one answer the same requests alike: the same status, headers and body, and the
same objects afterwards.

Both run beside one flock. Each request goes to the one, then to the other, with the buckets put
back in between. The test needs a binary of the old proxy, so it only runs when
``FLOCK_TEST_OLD_S3_PROXY`` names one. To build it, from the last release without
``app/s3-proxy/migrations``::

    git archive 9c764b64 | tar -x -C old
    docker build -f old/app/s3-proxy/Dockerfile -o built old
    FLOCK_TEST_OLD_S3_PROXY=$PWD/built/usr/local/bin/flock-s3-proxy \\
        uv run pytest -n 10 tests/s3/test_old_proxy.py
"""

from __future__ import annotations

import hashlib
import http.client
import os
import re
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

import pytest
from botocore.auth import S3SigV4Auth, S3SigV4QueryAuth
from botocore.awsrequest import AWSRequest
from botocore.credentials import Credentials

from app.api.src.s3_credentials import new_access_key_id, secret_for
from tests.app.s3_proxy import Process, reserve_port
from tests.app.test_models import Pusher, single
from tests.s3.conftest import Creds, S3Env, make_env

if TYPE_CHECKING:
    from tests.app.conftest import Flocks
    from tests.conftest import S3Server

OLD = os.environ.get("FLOCK_TEST_OLD_S3_PROXY")
pytestmark = pytest.mark.skipif(not OLD, reason="FLOCK_TEST_OLD_S3_PROXY isn't set")

DAY = 86400
BODY = b"what a client writes"
SEED = b"what was there before"
CALLERS = (
    "a member",
    "read-only",
    "a super admin outside the org",
    "of another org",
    "expired",
    "expired before the move",
    "made before the move",
    "older than the maximum",
    "revoked",
    "of a member who left",
    "of a member whose key stayed",
    "of a deleted org",
    "unknown",
    "a bad signature",
)
# Whose requests get past authentication, at least for some bucket.
ACCEPTED = {*CALLERS[:4], "made before the move"}


class OldProxy(Process):
    def binary(self) -> str:
        return str(OLD)


@dataclass(frozen=True)
class Answer:
    status: int
    headers: tuple[tuple[str, str], ...]
    body: str

    def __str__(self) -> str:
        code = re.search(r"<Code>(.*?)</Code>.*?<Message>(.*?)</Message>", self.body, re.DOTALL)
        return f"{self.status} {': '.join(code.groups()) if code else self.body[:300]}"


@dataclass(frozen=True)
class Request:
    """``send`` gets the id of the open multipart upload of its object, which differs."""

    name: str
    method: str
    path: str
    query: str = ""
    headers: dict[str, str] = field(default_factory=dict)
    body: bytes = b""
    presigned: int | None = None  # seconds
    escaped: bool = False  # its key percent-encoded throughout


@dataclass
class Dataset:
    env: S3Env
    old: OldProxy
    keys: dict[str, Creds]
    objects: dict[str, list[str]]  # by upstream bucket
    targets: list[tuple[str, str]]  # bucket and key, as a client names them
    upstream_names: dict[str, str]
    differs_knowingly: set[tuple[str, str]]
    seeded: dict[str, Any] = field(default_factory=dict)

    # ------------------------------------------------------------------ the buckets

    def restore(self, bucket: str) -> None:
        """Put back what isn't as it was in an upstream bucket: no multipart upload is open."""
        s3 = self.env.upstream()
        objects, uploads = self.content(bucket)
        was, _ = self.seeded.get(bucket, ({}, {}))
        for upload, (key, *_) in uploads.items():
            s3.abort_multipart_upload(Bucket=bucket, Key=key, UploadId=upload)
        for key in objects.keys() - set(self.objects[bucket]):
            s3.delete_object(Bucket=bucket, Key=key)
        for key in self.objects[bucket]:
            if key not in was or objects.get(key) != was[key]:
                s3.put_object(Bucket=bucket, Key=key, Body=SEED, Metadata={"seed": "1"})
        self.seeded[bucket] = self.content(bucket)

    def upload(self, bucket: str, key: str) -> str:
        """A new multipart upload of an upstream object, with one part."""
        if key not in self.objects.get(bucket, ()):
            return "none"
        s3 = self.env.upstream()
        upload = s3.create_multipart_upload(Bucket=bucket, Key=key)["UploadId"]
        s3.upload_part(Bucket=bucket, Key=key, UploadId=upload, PartNumber=1, Body=SEED)
        return upload

    def content(self, bucket: str) -> tuple[dict, dict]:
        """The objects of an upstream bucket, and its open multipart uploads with their parts."""
        s3 = self.env.upstream()
        objects = {
            o["Key"]: (o["ETag"], o["Size"])
            for o in s3.list_objects_v2(Bucket=bucket).get("Contents", [])
        }
        uploads = {}
        for upload in s3.list_multipart_uploads(Bucket=bucket).get("Uploads", []):
            key, upload_id = upload["Key"], upload["UploadId"]
            parts = s3.list_parts(Bucket=bucket, Key=key, UploadId=upload_id).get("Parts", [])
            uploads[upload_id] = (key, *((p["PartNumber"], p["ETag"]) for p in parts))
        return objects, uploads

    # ------------------------------------------------------------------ asking

    def ask(self, url: str, creds: Creds, request: Request, upload: str) -> Answer:
        path = quote(request.path, safe="/-_.~")
        if request.escaped:
            _, bucket, key = request.path.split("/", 2)
            path = f"/{bucket}/" + "".join(f"%{byte:02X}" for byte in key.encode())
        target = f"{path}?{request.query.replace('UPLOAD', upload)}".rstrip("?")
        signed = AWSRequest(request.method, url + target, request.headers)
        credentials = Credentials(creds.access_key_id, creds.secret_access_key)
        if request.presigned is None:
            signed.data = request.body
            S3SigV4Auth(credentials, "s3", "us-east-1").add_auth(signed)
        else:
            S3SigV4QueryAuth(credentials, "s3", "us-east-1", request.presigned).add_auth(signed)
        # Neither httpx nor urllib3 sends every path as it is.
        host = url.removeprefix("http://")
        conn = http.client.HTTPConnection(host, timeout=30)
        try:
            conn.request(
                request.method,
                str(signed.url).removeprefix(url),
                request.body or None,
                {**dict(signed.headers.items()), "Host": host},
            )
            answer = conn.getresponse()
            body = answer.read().decode("utf-8", "replace")
        finally:
            conn.close()
        ignored = {"date", "x-amz-request-id", "x-amz-id-2", "last-modified", "content-length"}
        headers = {k.lower(): v for k, v in answer.getheaders() if k.lower() not in ignored}
        return Answer(answer.status, tuple(sorted(headers.items())), plain(body, host))

    def differences(self, caller: str, requests: list[Request]) -> tuple[list[str], Counter]:
        """How the old proxy's answers differ from the new one's, and how many had each status."""
        found, statuses = [], Counter()
        creds = self.keys[caller]
        for bucket in self.objects:
            self.restore(bucket)
        for request in requests:
            answers, contents = [], []
            bucket, _, key = request.path[1:].partition("/")
            bucket = self.upstream_names.get(bucket, bucket)
            for url in (self.old.url, self.env.proxy_url):
                upload = self.upload(bucket, key) if "UPLOAD" in request.query else ""
                answers.append(self.ask(url, creds, request, upload))
                if request.method in ("GET", "HEAD") and not upload:
                    continue
                # A write that was refused is looked for where it would have gone.
                everywhere = answers[-1].status < 300
                after = {
                    name: self.content(name)
                    for name in self.objects
                    if everywhere or name == bucket
                }
                changed = {
                    name: (objects, sorted(uploads.values()))
                    for name, (objects, uploads) in after.items()
                    if (objects, uploads) != self.seeded[name]
                }
                contents.append(changed)
                for name in changed:
                    self.restore(name)
            statuses[answers[0].status] += 1
            what = f"{caller}: {request.name} {request.path!r}"
            if answers[0] != answers[1]:
                found.append(f"{what}\n  old: {answers[0]}\n  new: {answers[1]}")
                if (answers[0].status, answers[0].body) == (answers[1].status, answers[1].body):
                    found[-1] += (
                        f"\n  headers: {answers[0].headers}\n           {answers[1].headers}"
                    )
            if contents and contents[0] != contents[1]:
                found.append(f"{what}\n  leaves other objects")
        return found, statuses


def plain(body: str, host: str) -> str:
    """Without what differs from one request to the next: ids, times and the proxy's port."""
    for tag in ("RequestId", "HostId", "UploadId", "LastModified", "Initiated"):
        body = re.sub(f"<{tag}>.*?</{tag}>", f"<{tag}/>", body)
    return body.replace(host, "HOST")


# ---------------------------------------------------------------------- the dataset


@pytest.fixture(scope="module")
def dataset(make_module_flock: Flocks, s3_server: S3Server) -> Iterator[Dataset]:
    env = make_env(make_module_flock, s3_server)
    flock = env.flock
    for name in ("dave", "erin", "sue"):
        env.users[name] = flock.add_user(
            f"{name}@flock.test", org="lab" if name == "sue" else "flock"
        )
    env.sql("UPDATE users SET is_superadmin = true WHERE pk = $1", env.users["sue"].id)
    assert env.api("admin").post("/api/v1/orgs", {"name": "gone"}).status == 201
    env.users["greg"] = flock.add_user("greg@flock.test", org="gone")

    # ------------------------------ buckets, projects and uploads
    for org, bucket in (("flock", "data"), ("flock", "removed"), ("lab", "theirs")):
        env.bucket(org, name=bucket)
    upstream_names = {name: env.upstream_name(name) for name in ("data", "removed")}
    upstream_names |= {name: env.upstream_name(name) for name in ("flock-datasets", "flock-models")}
    lab = {name: env.upstream_name(name, "lab") for name in ("theirs", "flock-datasets")}
    env.sql("UPDATE s3_buckets SET deleted_at = now() WHERE name = 'removed'")
    projects = {}
    for name in ("live", "dead"):
        made = env.api("alice").post("/api/v1/projects", {"entity": "flock", "name": name})
        assert made.status == 201, made.body
        projects[name] = flock.call(flock.store.project("flock", name)).pk
    assert (
        env.api("admin").post("/api/v1/projects", {"entity": "lab", "name": "theirs"}).status == 201
    )
    projects["theirs"] = flock.call(flock.store.project("lab", "theirs")).pk
    env.sql("UPDATE projects SET deleted_at = now() WHERE pk = $1", projects["dead"])

    alice, bob = Pusher(flock, env.api("alice")), Pusher(flock, env.api("bob"))
    files = single()
    prefixes = {}
    for state, pusher in (("mine", alice), ("bobs", bob), ("committed", alice), ("aborted", alice)):
        opened = pusher.open(f"m-{state}", files)
        assert opened.status == 201, opened.body
        prefixes[state] = opened.json()["prefix"]
        if state == "committed":
            pusher.put(opened.json(), files)
            assert pusher.commit(f"m-{state}", opened.json()["ulid"], files).status == 200
        elif state == "aborted":
            path = f"/api/v1/orgs/flock/models/m-{state}/uploads/{opened.json()['ulid']}"
            assert pusher.api.delete(path).status == 204

    # ------------------------------ what a client may name
    mine = prefixes["mine"]
    ulid = mine.split("/")[-2]
    live = projects["live"]
    folders = {
        "flock-datasets": [
            "set/a",
            *(f"-projects/{projects[name]}/a" for name in ("live", "dead", "theirs")),
            f"-projects/{live}/deep/er/a",
            f"-projects/{live}",
            f"-projects/{live}/",
            f"-projects/{live}\n",
            f"-projects/{live}\n/a",
            f"-projects/{live}x/a",
            f"-projects/ {live}/a",
            f"-projects/+{live}/a",
            f"-projects/0{live}/a",
            f"-projects/-{live}/a",
            f"-projects//{live}/a",
            f"-projects/{live}//a",
            f"-projects/{live}/../{projects['dead']}/a",
            f"-projects/{'9' * 18}/a",
            f"-projects/{'9' * 30}/a",
            "-projects/\u0661/a",  # a digit, but not one of ours
            "-projects/",
            "-projects",
            "-projectsx/a",
            f"-Projects/{live}/a",
            f"/-projects/{live}/a",
            f"x/-projects/{projects['dead']}/a",
        ],
        "flock-models": [
            *(prefix + "config.json" for prefix in prefixes.values()),
            mine + "deep/er/a",
            mine,
            mine.rstrip("/"),
            mine + "/a",
            mine + "../a",
            mine + "\n",
            mine + f"u/{prefixes['bobs'].split('/')[-2]}/a",
            f"other/u/{ulid}/a",
            f"x/m-mine/u/{ulid}/a",
            f"m-mine/u/{ulid.lower()}/a",
            f"m-mine/U/{ulid}/a",
            f"m-mine//u/{ulid}/a",
            f"m-mine/u//{ulid}/a",
            f"/u/{ulid}/a",
            f"u/{ulid}/a",
            f"M-mine/u/{ulid}/a",
            f"m-mine/u/{ulid[:-1]}/a",
            f"m-mine/u/{'0' * 26}/a",
            "m-mine/a",
            "a",
        ],
    }
    targets = [("data", key) for key in ("a", "dir/b", "dir/c d+é", "not there", "dir//e", "f&<>")]
    targets += [(bucket, key) for bucket, keys in folders.items() for key in keys]
    targets += [
        (upstream_names["flock-datasets"], key)
        for key in ("set/a", *(f"-projects/{projects[name]}/a" for name in ("live", "dead")))
    ]
    targets += [
        ("removed", "a"),
        ("missing", "a"),
        ("theirs", "a"),
        (upstream_names["data"], "a"),
        (upstream_names["flock-models"], mine + "a"),
        (lab["theirs"], "a"),
        (lab["flock-datasets"], "set/a"),
        (lab["flock-datasets"], f"-projects/{projects['theirs']}/a"),
    ]

    # ------------------------------ keys
    keys = {
        "a member": env.key("alice"),
        "read-only": env.key("alice", read_only=True),
        "a super admin outside the org": env.key("sue", org="flock"),
        "of another org": env.key("olga"),
        "expired": env.key("alice"),
        "older than the maximum": env.key("alice"),
        "revoked": env.key("alice"),
        "of a member who left": env.key("dave"),
        "of a member whose key stayed": env.key("erin"),
        "of a deleted org": env.key("greg"),
        "unknown": Creds(new_access_key_id(), "x" * 43),
    }
    keys["a bad signature"] = Creds(keys["a member"].access_key_id, "x" * 43)
    [[secret]] = env.sql("SELECT value FROM meta WHERE key = 's3_key_secret'")
    for name, expires in (("expired before the move", -DAY), ("made before the move", DAY)):
        access_key_id = new_access_key_id()
        keys[name] = Creds(access_key_id, secret_for(secret, access_key_id))
        env.sql(
            "INSERT INTO s3_keys (access_key_id, user_pk, org_pk, name, read_only, created_at, "
            "expires_at) SELECT $1, $2, pk, 'old', false, now() - interval '2 days', "
            "now() + $3 * interval '1 second' FROM orgs WHERE name = 'flock'",
            access_key_id,
            env.users["alice"].id,
            expires,
        )
    flock.settle_s3()
    for sql in (env.sql, env.proxy_sql):
        expire = "UPDATE {} SET expires_at = now() - interval '1 minute' WHERE access_key_id = $1"
        age = "UPDATE {} SET created_at = now() - interval '40 days' WHERE access_key_id = $1"
        table = "s3_keys" if sql == env.sql else "keys"
        sql(expire.format(table), keys["expired"].access_key_id)
        sql(age.format(table), keys["older than the maximum"].access_key_id)
    for table in ("s3_keys", "keys"):
        sql = env.sql if table == "s3_keys" else env.proxy_sql
        ago = f"UPDATE {table} SET expires_at = NULL WHERE access_key_id = $1"
        sql(ago, keys["older than the maximum"].access_key_id)
    env.sql(f"UPDATE orgs SET s3_key_max_ttl = {30 * DAY} WHERE name = 'flock'")
    mine_keys = env.api("alice").get("/api/v1/me/s3-keys").json()["keys"]
    [revoked] = [k["id"] for k in mine_keys if k["access_key_id"] == keys["revoked"].access_key_id]
    assert env.api("alice").delete(f"/api/v1/me/s3-keys/{revoked}").status == 204
    dave = f"/api/v1/orgs/flock/members/{env.users['dave'].id}"
    assert env.api("admin").delete(dave).status == 204
    env.sql("DELETE FROM memberships WHERE user_pk = $1", env.users["erin"].id)
    flock.call(flock.store.delete_org(flock.call(flock.store.org("gone")), force=True))
    flock.settle_s3()

    # ------------------------------ what is there, and the two proxies
    objects: dict[str, list[str]] = {name: [] for name in (*upstream_names.values(), *lab.values())}
    for bucket, key in targets:
        name = upstream_names.get(bucket, lab.get(bucket, bucket))
        # moto takes no line breaks
        there = key != "not there" and "\n" not in key
        if name in objects and there and key not in objects[name]:
            objects[name].append(key)
    objects[lab["theirs"]] = ["a"]
    del objects[upstream_names["removed"]]  # Flock removes it soon
    settings = flock.store.settings
    sock = reserve_port()
    old = OldProxy(
        {
            "FLOCK_DATABASE_URL": flock.database_url,
            "FLOCK_WEB_URL": settings.web_url or "",
            "FLOCK_S3_UPSTREAM_ENDPOINT": settings.s3_upstream_endpoint or "",
            "FLOCK_S3_UPSTREAM_REGION": settings.s3_upstream_region,
            "FLOCK_S3_UPSTREAM_ACCESS_KEY_ID": settings.s3_upstream_access_key_id or "",
            "FLOCK_S3_UPSTREAM_SECRET_ACCESS_KEY": settings.s3_upstream_secret_access_key or "",
            "FLOCK_S3_PUBLIC_URL": f"http://127.0.0.1:{sock.getsockname()[1]}",
            "FLOCK_S3_WORKERS": "2",
        },
        sock,
    )
    known = {f"-projects/0{live}/a", f"-projects/{live}\n"}
    yield Dataset(
        env,
        old,
        keys,
        objects,
        targets,
        {**upstream_names, "theirs": lab["theirs"]},
        {(bucket, key) for bucket in ("flock-datasets",) for key in known},
    )
    old.stop()


# ---------------------------------------------------------------------- the requests


def dotted(key: str) -> bool:
    return not {".", ".."}.isdisjoint(key.split("/"))


def bucket_requests(data: Dataset) -> Iterator[Request]:
    yield Request("ListBuckets", "GET", "/")
    yield Request("ListBuckets with a parameter", "GET", "/", "max-buckets=1")
    yield Request("a POST to no bucket", "POST", "/")
    for bucket in dict.fromkeys(bucket for bucket, _ in data.targets):
        path = f"/{bucket}"
        yield Request("HeadBucket", "HEAD", path)
        yield Request("GetBucketLocation", "GET", path, "location=")
        yield Request("ListObjects", "GET", path)
        yield Request(
            "ListObjects of a folder", "GET", path, "delimiter=%2F&max-keys=2&prefix=dir%2F"
        )
        yield Request("ListObjectsV2", "GET", path, "list-type=2")
        yield Request("ListObjectsV2 of a page", "GET", path, "list-type=2&max-keys=1")
        yield Request(
            "ListObjectsV2 of -projects/",
            "GET",
            path,
            "delimiter=%2F&list-type=2&prefix=-projects%2F",
        )
        yield Request("a presigned ListObjectsV2", "GET", path, "list-type=2", presigned=60)
        yield Request("CreateBucket", "PUT", path)
        yield Request("DeleteBucket", "DELETE", path)
        for query in ("acl=", "uploads=", "versions=", "policy=", "versioning="):
            yield Request(f"GET ?{query}", "GET", path, query)
        yield Request("PutBucketPolicy", "PUT", path, "policy=", body=b"{}")
        for names in (["a", "set/a"], [key for name, key in data.targets if name == bucket]):
            yield Request(
                f"DeleteObjects of {len(names)}", "POST", path, "delete=", body=delete(names)
            )
        yield Request("DeleteObjects of nonsense", "POST", path, "delete=", body=b"<nonsense")


def delete(keys: list[str]) -> bytes:
    escaped = (
        key.replace("&", "&amp;").replace("<", "&lt;").replace("\n", "&#10;") for key in keys
    )
    objects = "".join(f"<Object><Key>{key}</Key></Object>" for key in escaped)
    return f"<Delete>{objects}</Delete>".encode()


COMPLETE = (
    b"<CompleteMultipartUpload><Part><PartNumber>1</PartNumber><ETag>%s</ETag></Part>"
    b"</CompleteMultipartUpload>"
)


def object_requests(data: Dataset, bucket: str, key: str) -> Iterator[Request]:
    path = f"/{bucket}/{key}"
    copy_from = {"x-amz-copy-source": "/data/a"}
    this = {"x-amz-copy-source": quote(path, safe="/-_.~")}
    etag = f'"{hashlib.md5(SEED).hexdigest()}"'
    yield Request("GetObject", "GET", path)
    yield Request("GetObject of a range", "GET", path, headers={"Range": "bytes=2-5"})
    yield Request("GetObject unless it changed", "GET", path, headers={"If-None-Match": etag})
    yield Request("HeadObject", "HEAD", path)
    yield Request("a presigned GET", "GET", path, presigned=60)
    yield Request("a presigned GET for too long", "GET", path, presigned=8 * DAY)
    yield Request("GetObjectAcl", "GET", path, "acl=")
    yield Request("GetObjectTagging", "GET", path, "tagging=")
    yield Request("PutObject", "PUT", path, body=BODY, headers={"x-amz-meta-sha256": "1"})
    yield Request("PutObject, escaped", "PUT", path, body=BODY, escaped=True)
    yield Request("a presigned PUT", "PUT", path, body=BODY, presigned=60)
    yield Request("PutObjectTagging", "PUT", path, "tagging=", body=b"<Tagging/>")
    yield Request("CopyObject to it", "PUT", path, headers=copy_from)
    yield Request("CopyObject from it", "PUT", "/data/copied", headers=this)
    yield Request("CopyObject onto itself", "PUT", path, headers=this)
    yield Request("CreateMultipartUpload", "POST", path, "uploads=")
    yield Request("UploadPart", "PUT", path, "partNumber=2&uploadId=UPLOAD", body=BODY)
    yield Request("UploadPartCopy", "PUT", path, "partNumber=2&uploadId=UPLOAD", headers=copy_from)
    yield Request("ListParts", "GET", path, "uploadId=UPLOAD")
    yield Request(
        "CompleteMultipartUpload", "POST", path, "uploadId=UPLOAD", body=COMPLETE % etag.encode()
    )
    yield Request("AbortMultipartUpload", "DELETE", path, "uploadId=UPLOAD")
    yield Request("RestoreObject", "POST", path, "restore=")
    yield Request("DeleteObject", "DELETE", path)
    yield Request("DeleteObject of a version", "DELETE", path, "versionId=1")


# Each on a flock of its own, if there are workers for it.
@pytest.mark.parametrize(
    "caller", [pytest.param(name, marks=pytest.mark.xdist_group(name)) for name in CALLERS]
)
def test_both_proxies_answer_alike(dataset: Dataset, caller: str) -> None:
    requests = list(bucket_requests(dataset))
    for bucket, key in dataset.targets:
        if (bucket, key) not in dataset.differs_knowingly and not dotted(key):
            requests += object_requests(dataset, bucket, key)
    found, statuses = dataset.differences(caller, requests)
    print(f"{caller}: {len(requests)} requests, answered {dict(statuses)}")
    assert not found, f"{len(found)} of {len(requests)} differ:\n" + "\n".join(found)
    assert (200 in statuses) == (caller in ACCEPTED)


def test_keys_with_dots_are_refused_now(dataset: Dataset) -> None:
    """The old proxy asked the storage for the path with its dots resolved, which moto takes and a
    storage that checks signatures refuses."""
    creds = dataset.keys["a member"]
    keys = [(bucket, key) for bucket, key in dataset.targets if dotted(key)]
    assert keys
    before = {name: dataset.content(name) for name in dataset.objects}
    for bucket, key in keys:
        for request in object_requests(dataset, bucket, key):
            if request.name == "CopyObject to it" or request.path == f"/{bucket}/{key}":
                answer = dataset.ask(dataset.env.proxy_url, creds, request, "none")
                assert answer.status == 400, (request, answer)
    assert {name: dataset.content(name) for name in dataset.objects} == before


def test_odd_spellings_of_a_project_are_refused_now(dataset: Dataset) -> None:
    """The other difference meant: a grant is for a folder, not for the number it spells."""
    creds = dataset.keys["a member"]
    for bucket, key in sorted(dataset.differs_knowingly):
        put = Request("PutObject", "PUT", f"/{bucket}/{key}", body=BODY)
        assert dataset.ask(dataset.old.url, creds, put, "").status != 403  # moto's own answer
        assert dataset.ask(dataset.env.proxy_url, creds, put, "").status == 403
    dataset.seeded.clear()
