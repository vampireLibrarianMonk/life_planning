#!/usr/bin/env python3
"""Photo and video upload drill (deploy/drill/; plan: deploy/failover/UPLOAD_TESTS.md).

Runs against the PUBLIC site and touches ONLY a throwaway profile ("DRILL <time>")
that `setup` creates. It refuses to run against profile 1.

  setup                 create the throwaway profile (same as drill.py setup)
  make DIR              write the test files and manifest.json (SHA-256 of each)
  photo FILE            upload through the buffered path (POST /gallery/)
  video FILE            upload through initiate, part PUTs and finalize, the way the browser does
        --abandon-after N   send only N parts, then stop (leaves a pending upload)
        --pause-after N     send N parts, then wait until --continue-file exists, then send the
                            rest and finalize (a browser caught in the middle of a failover:
                            the remaining parts still go to the same S3 bucket, but finalize
                            goes through the site, which may now be the other region)
  verify                download every recorded item (not deleted) and compare SHA-256
  delete ID             delete one recorded item through the app, as a user would
  where                 for every recorded item, show its file in BOTH uploads buckets:
                        live, hidden by a delete marker, or absent (needs boto3, .arn-env)
  parts                 list incomplete multipart uploads in the uploads bucket(s)
  teardown              archive and delete the throwaway profile (also deletes the saved session)

  --west-direct         send site requests to the us-west-2 service itself (TLS name and
                        Host stay the site's), so the standby can be tested without
                        moving traffic. S3 requests are unaffected.

Every step prints one line: what was done, HTTP status, which region answered.
Credentials: the admin secret (ADMIN_SECRET_ARN), or LP_ADMIN_USER and LP_ADMIN_PASSWORD
for a local server. State: --state (default ~/lp_upload_state.json, mode 600).
The session cookie is kept in ~/lp_upload_cookies.txt (mode 600) and reused.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import http.client
import http.cookiejar
import json
import os
import socket
import ssl
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import drill  # noqa: E402  (shared client, state file and profile setup/teardown)

MB = 1024 * 1024
PART = 8 * MB  # must equal MULTIPART_PART_BYTES in routes/gallery.py
WEST_HOST = os.environ.get("LP_WEST_HOST", "")  # e.g. <id>.us-west-2.awsapprunner.com


# ---- connecting ---------------------------------------------------------


def _west_handler(site_host: str, west_host: str):
    """HTTPS handler that sends the site's own name to the west service.

    The TLS name and Host header stay the site's (the WAF blocks the default
    App Runner host name); only the TCP target changes. Other hosts (S3) are normal.
    """

    class Conn(http.client.HTTPSConnection):
        def connect(self):
            if self.host != site_host:
                return super().connect()
            sock = socket.create_connection((west_host, 443), timeout=self.timeout)
            self.sock = ssl.create_default_context().wrap_socket(sock, server_hostname=site_host)

    class Handler(urllib.request.HTTPSHandler):
        def https_open(self, req):
            return self.do_open(Conn, req)

    return Handler()


COOKIES = Path(os.environ.get("LP_UPLOAD_COOKIES", str(Path.home() / "lp_upload_cookies.txt")))


def connect(west_direct: bool = False) -> drill.Client:
    """Return a logged-in client. The session cookie is saved (mode 600) and reused,
    because the app allows only 10 logins per 5 minutes per user."""
    c = drill.Client(drill.SITE)
    c.jar = http.cookiejar.LWPCookieJar(str(COOKIES))
    handlers = [urllib.request.HTTPCookieProcessor(c.jar)]
    if west_direct:
        if not WEST_HOST:
            sys.exit("--west-direct needs LP_WEST_HOST (the west service's own host name)")
        handlers.insert(0, _west_handler(urllib.parse.urlparse(drill.SITE).hostname, WEST_HOST))
    c.opener = urllib.request.build_opener(*handlers)
    if COOKIES.exists():
        try:
            c.jar.load(ignore_discard=True)
            if c.call("GET", "/api/profiles/")[0] == 200:
                return c
        except (OSError, http.cookiejar.LoadError):
            pass
        c.jar.clear()
    user, pw = os.environ.get("LP_ADMIN_USER"), os.environ.get("LP_ADMIN_PASSWORD")
    c.login(*((user, pw) if user and pw else drill.admin_credentials()))
    c.jar.save(ignore_discard=True)
    os.chmod(COOKIES, 0o600)
    return c


def profile_id(st: dict) -> int:
    pid = st.get("profile_id") or sys.exit("run setup first")
    if pid == 1:
        sys.exit("refusing to run against profile 1")
    return pid


def step(c: drill.Client, what: str, code: int, extra: str = "") -> None:
    region, role = c.where()
    print(f"{what:<44} HTTP {code:<3} {region}/{role} {extra}".rstrip())


# ---- files --------------------------------------------------------------


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(MB), b""):
            h.update(chunk)
    return h.hexdigest()


def cmd_make(a, st, sp):
    out = Path(a.dir)
    out.mkdir(parents=True, exist_ok=True)
    jpeg = b"\xff\xd8\xff\xe0"
    specs = {
        "p-tiny.jpg": jpeg + os.urandom(64),
        "p-2m.jpg": jpeg + os.urandom(2 * MB),
        # Bytes that text-pattern WAF rules match. A real photo can contain them by chance.
        "p-text.jpg": jpeg
        + os.urandom(2000)
        + b"<script>alert(1)</script>' OR 1=1 --http://x.example/a.php?f=http://x.example/b"
        + os.urandom(2000),
        "p-24m.jpg": jpeg + os.urandom(24 * MB),
        "p-26m.jpg": jpeg + os.urandom(26 * MB),
        "v-20m.mp4": os.urandom(20 * MB),
        "v-40m.mp4": os.urandom(40 * MB),
    }
    manifest = {}
    for name, data in specs.items():
        (out / name).write_bytes(data)
        manifest[name] = {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
    (out / "manifest.json").write_text(json.dumps(manifest, indent=1))
    for n, m in manifest.items():
        print(f"{n:<12} {m['bytes']:>10} bytes  {m['sha256'][:16]}…")


# ---- uploads ------------------------------------------------------------


def key_from_url(url: str) -> str:
    """The storage key inside a file URL: a presigned S3 URL, or the local /api/uploads/ path."""
    path = urllib.parse.urlparse(url).path.lstrip("/")
    if path.startswith("api/uploads/"):
        path = path[len("api/uploads/"):]
    return urllib.parse.unquote(path)


def _record(st, sp, name, path, media_id, region, kind, url=None):
    if any(u["id"] == media_id for u in st.get("uploads", [])):
        return  # a re-upload of the same file is answered with the same id
    st.setdefault("uploads", []).append(
        {"name": name, "id": media_id, "sha256": sha256_file(path), "bytes": path.stat().st_size,
         "region": region, "kind": kind, "at": drill.now(), "key": key_from_url(url) if url else None}
    )
    drill.save_state(sp, st)


def cmd_photo(a, st, sp):
    pid, path = profile_id(st), Path(a.file)
    c = connect(a.west_direct)
    boundary = "----" + os.urandom(8).hex()
    mime = "image/jpeg" if path.suffix == ".jpg" else "application/octet-stream"
    payload = (
        f'--{boundary}\r\nContent-Disposition: form-data; name="files"; filename="{path.name}"\r\n'
        f"Content-Type: {mime}\r\n\r\n"
    ).encode() + path.read_bytes() + f"\r\n--{boundary}--\r\n".encode()
    code, body, _ = c.call("POST", f"/api/profiles/{pid}/gallery/", raw=payload,
                           ctype=f"multipart/form-data; boundary={boundary}", timeout=120)
    detail = ""
    if code in (200, 201):
        item = json.loads(body)[0]
        detail = f"id={item['id']} reused={item.get('reused')}"
        _record(st, sp, path.name, path, item["id"], c.where()[0], "photo", item.get("url"))
    else:
        detail = body[:120].decode("utf-8", "replace").replace("\n", " ")
    step(c, f"photo {path.name} ({path.stat().st_size // 1024} KB)", code, detail)
    sys.exit(0 if code in (200, 201) else 1)


def _put(c: drill.Client, url: str, data: bytes, checksum: str | None, ctype: str) -> tuple[int, str | None]:
    """PUT one part. A presigned S3 URL carries its own authorisation and gets no
    cookie; a URL on the site itself (the local receiver) goes through the session."""
    req = urllib.request.Request(url, data=data, method="PUT")
    req.add_header("Content-Type", ctype)
    req.add_header("Origin", drill.SITE)  # S3 CORS is checked against this
    if checksum:
        req.add_header("x-amz-checksum-sha256", checksum)
    own_site = url.startswith(drill.SITE)
    opener = c.opener if own_site else urllib.request.build_opener()
    try:
        with opener.open(req, timeout=180) as r:
            return r.status, r.headers.get("ETag")
    except urllib.error.HTTPError as e:
        return e.code, None


def wait_for_file(path: str, seconds: int = 1800) -> bool:
    """Block until `path` exists. Returns False if it never appears within `seconds`."""
    import time

    end = time.time() + seconds
    while time.time() < end:
        if os.path.exists(path):
            return True
        time.sleep(2)
    return False


def cmd_video(a, st, sp):
    pid, path = profile_id(st), Path(a.file)
    c = connect(a.west_direct)
    size = path.stat().st_size
    chunks = [(i, min(i + PART, size)) for i in range(0, size, PART)]
    with path.open("rb") as f:
        sums = []
        for lo, hi in chunks:
            f.seek(lo)
            sums.append(base64.b64encode(hashlib.sha256(f.read(hi - lo)).digest()).decode())
    ctype = "video/mp4"
    req = {"filename": path.name, "content_type": ctype, "size_bytes": size, "part_checksums": sums}
    code, body, _ = c.call("POST", f"/api/profiles/{pid}/gallery/uploads/initiate", req, timeout=60)
    if code != 201:
        step(c, f"video {path.name} initiate", code, body[:120].decode("utf-8", "replace"))
        sys.exit(1)
    init = json.loads(body)
    if init["method"] == "existing":
        step(c, f"video {path.name} initiate", code, f"existing id={init['media_id']} (no transfer)")
        _record(st, sp, path.name, path, init["media_id"], c.where()[0], "video")
        return
    step(c, f"video {path.name} initiate", code, f"{init['method']} id={init['media_id']} parts={len(chunks)}")
    parts = None
    with path.open("rb") as f:
        if init["method"] == "multipart":
            parts = []
            for n, (lo, hi) in enumerate(chunks):
                if a.abandon_after is not None and n >= a.abandon_after:
                    print(f"abandoned after {n} of {len(chunks)} parts (pending id={init['media_id']})")
                    st["pending"] = {"id": init["media_id"], "name": path.name}
                    drill.save_state(sp, st)
                    return
                if a.pause_after is not None and n == a.pause_after:
                    print(f"paused after {n} of {len(chunks)} parts; waiting for {a.continue_file}", flush=True)
                    if not wait_for_file(a.continue_file):
                        sys.exit("gave up waiting for the continue file")
                    print("continuing", flush=True)
                f.seek(lo)
                pcode, etag = _put(c, init["part_urls"][n], f.read(hi - lo), sums[n], ctype)
                print(f"  part {n + 1}/{len(chunks)}  S3 HTTP {pcode}  etag={'yes' if etag else 'NO'}")
                if pcode != 200 or not etag:
                    sys.exit(1)
                parts.append({"part_number": n + 1, "etag": etag, "checksum_sha256": sums[n]})
        else:  # local server: one PUT to the app's own receiver
            url = init["upload_url"]
            url = drill.SITE + url if url.startswith("/") else url
            pcode, _ = _put(c, url, f.read(), None, ctype)
            print(f"  single PUT HTTP {pcode}")
            if pcode >= 300:
                sys.exit(1)
    code, body, _ = c.call("POST", f"/api/profiles/{pid}/gallery/uploads/{init['media_id']}/finalize",
                           {"parts": parts}, timeout=120)
    item = json.loads(body) if code == 200 else {}
    step(c, f"video {path.name} finalize", code, item.get("status") or body[:120].decode("utf-8", "replace"))
    if code == 200:
        _record(st, sp, path.name, path, init["media_id"], c.where()[0], "video", item.get("url"))
    sys.exit(0 if code == 200 else 1)


# ---- verify, parts, teardown -------------------------------------------


def cmd_verify(a, st, sp):
    pid = profile_id(st)
    c = connect(a.west_direct)
    code, body, _ = c.call("GET", f"/api/profiles/{pid}/gallery/")
    items = {i["id"]: i for i in json.loads(body)} if code == 200 else {}
    bad = 0
    for u in st.get("uploads", []):
        if u.get("deleted_on"):
            if u["id"] in items:
                print(f"STILL LISTED  id={u['id']} {u['name']} (deleted on {u['deleted_on']})")
                bad += 1
            continue
        it = items.get(u["id"])
        if not it:
            print(f"MISSING  id={u['id']} {u['name']} (uploaded on {u['region']})")
            bad += 1
            continue
        url = it["url"]
        url = drill.SITE + url if url.startswith("/") else url
        h, n = hashlib.sha256(), 0
        try:
            with c.opener.open(urllib.request.Request(url), timeout=180) as r:
                for chunk in iter(lambda: r.read(MB), b""):
                    h.update(chunk)
                    n += len(chunk)
            ok = h.hexdigest() == u["sha256"] and n == u["bytes"]
            why = "" if ok else f" got {n} bytes {h.hexdigest()[:12]}"
        except Exception as e:  # noqa: BLE001 - a failed download is the result
            ok, why = False, f" {e}"
        print(f"{'ok      ' if ok else 'BROKEN  '}id={u['id']} {u['name']:<12} from {u['region']}{why}")
        bad += 0 if ok else 1
    live = [u for u in st.get("uploads", []) if not u.get("deleted_on")]
    print(f"{len(live)} expected, {len(items)} in gallery, {bad} bad")
    sys.exit(1 if bad else 0)


def cmd_delete(a, st, sp):
    pid = profile_id(st)
    c = connect(a.west_direct)
    mid = int(a.arg)
    rec = next((u for u in st.get("uploads", []) if u["id"] == mid), None)
    if rec is None:
        sys.exit(f"id {mid} is not one of this drill's recorded uploads; refusing")
    code, body, _ = c.call("DELETE", f"/api/profiles/{pid}/gallery/{mid}")
    step(c, f"delete id={mid} {rec['name']}", code)
    if code == 204:
        rec["deleted_on"] = c.where()[0]
        rec["deleted_at"] = drill.now()
        drill.save_state(sp, st)
    sys.exit(0 if code == 204 else 1)


def bucket_state(s3, bucket: str, key: str) -> str:
    """What a bucket shows for one key: live, hidden (a delete marker is newest), or absent.

    Uses S3's own IsLatest flag rather than comparing timestamps, which tie within a second.
    """
    r = s3.list_object_versions(Bucket=bucket, Prefix=key)
    versions = [v for v in r.get("Versions", []) if v["Key"] == key]
    markers = [m for m in r.get("DeleteMarkers", []) if m["Key"] == key]
    if not versions and not markers:
        return "absent"
    if any(m.get("IsLatest") for m in markers):
        return f"hidden ({len(versions)} old version kept)"
    return "LIVE"


def cmd_where(a, st, sp):
    import boto3

    east, west = os.environ.get("UPLOADS_BUCKET"), os.environ.get("UPLOADS_BUCKET_WEST")
    if not east or not west:
        sys.exit("UPLOADS_BUCKET and UPLOADS_BUCKET_WEST are not set (source .arn-env)")
    s3e, s3w = boto3.client("s3", region_name="us-east-1"), boto3.client("s3", region_name="us-west-2")
    print(f"{'id':>4} {'name':<12} {'made on':<10} {'deleted':<10} {'east bucket':<26} west bucket")
    for u in st.get("uploads", []):
        if not u.get("key"):
            print(f"{u['id']:>4} {u['name']:<12} (no storage key recorded)")
            continue
        print(f"{u['id']:>4} {u['name']:<12} {u['region']:<10} {u.get('deleted_on') or '-':<10} "
              f"{bucket_state(s3e, east, u['key']):<26} {bucket_state(s3w, west, u['key'])}")


def cmd_parts(a, st, sp):
    total = 0
    for bucket_env, region in (("UPLOADS_BUCKET", "us-east-1"), ("UPLOADS_BUCKET_WEST", "us-west-2")):
        bucket = os.environ.get(bucket_env)
        if not bucket:
            print(f"{bucket_env} not set (source .arn-env)")
            continue
        out = subprocess.run(
            ["aws", "s3api", "list-multipart-uploads", "--bucket", bucket, "--region", region,
             "--query", "Uploads[].Key", "--output", "json"],
            capture_output=True, text=True, timeout=60)
        keys = json.loads(out.stdout or "null") or []
        total += len(keys)
        print(f"{region}: {len(keys)} incomplete multipart upload(s) {keys[:3]}")
    sys.exit(1 if total else 0)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["setup", "make", "photo", "video", "verify", "delete", "where", "parts", "teardown"])
    ap.add_argument("arg", nargs="?", help="DIR for make, FILE for photo and video")
    ap.add_argument("--state", default=str(Path.home() / "lp_upload_state.json"))
    ap.add_argument("--abandon-after", type=int, default=None)
    ap.add_argument("--pause-after", type=int, default=None)
    ap.add_argument("--continue-file", default=str(Path.home() / "lp_upload_continue"))
    ap.add_argument("--west-direct", action="store_true")
    a = ap.parse_args()
    a.dir = a.file = a.arg
    sp = Path(a.state)
    st = drill.load_state(sp)
    drill.connect = lambda: connect(a.west_direct)  # setup and teardown reuse drill.py's flow
    cmds = {"setup": drill.cmd_setup, "make": cmd_make, "photo": cmd_photo, "video": cmd_video,
            "verify": cmd_verify, "delete": cmd_delete, "where": cmd_where, "parts": cmd_parts,
            "teardown": drill.cmd_teardown}
    if a.cmd in ("make", "photo", "video", "delete") and not a.arg:
        sys.exit(f"{a.cmd} needs an argument")
    try:
        cmds[a.cmd](a, st, sp)
    finally:
        if a.cmd == "teardown":
            COOKIES.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
