#!/usr/bin/env python3
"""Failover drill load + verification harness (deploy/drill/).

Runs against the PUBLIC site and touches ONLY a throwaway profile it creates.
It never reads or writes any other profile.

  setup     create the throwaway profile "DRILL <timestamp>"; print its id
  writer    write continuously (one contact per --interval seconds) through
            the public site, logging every acknowledged write (HTTP 201) with
            the region and db_role that answered. Runs until stopped (Ctrl-C /
            SIGTERM) or --duration.
  verify    compare the writer's log with what the site serves NOW. Reports:
            acknowledged-but-missing writes (DATA LOSS), refused writes (503
            standby), errors, and the switch-over timeline.
  media     upload one photo through the Gallery (and optionally a large
            video) and record its id, for the post-fail-back check.
  teardown  archive + fully delete the throwaway profile (uses the archive
            token flow; removes its media files and contacts).

State lives in a JSON file (--state, default ~/lp_drill_state.json, mode 600).
Credentials come from the admin secret in AWS Secrets Manager, read at start.
"""

from __future__ import annotations

import argparse
import http.cookiejar
import json
import os
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timezone

UTC = timezone.utc  # datetime.UTC needs Python 3.11; operators may run 3.10
from pathlib import Path

SITE = os.environ.get("LP_SITE", "https://life-planning.my-deployment.com")


def now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


class Client:
    """Minimal cookie-session client for the public site."""

    def __init__(self, site: str):
        self.site = site.rstrip("/")
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))

    def call(self, method: str, path: str, body=None, raw: bytes | None = None, ctype=None, timeout=15):
        data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
        req = urllib.request.Request(self.site + path, data=data, method=method)
        req.add_header("Accept", "application/json")
        req.add_header("Origin", self.site)
        if data is not None:
            req.add_header("Content-Type", ctype or "application/json")
        try:
            with self.opener.open(req, timeout=timeout) as r:
                return r.status, r.read(), dict(r.headers)
        except urllib.error.HTTPError as e:
            return e.code, e.read(), dict(e.headers or {})
        except Exception as e:  # noqa: BLE001 - network errors are data for the drill
            return 0, str(e).encode(), {}

    def login(self, username: str, password: str) -> None:
        code, body, _ = self.call("POST", "/api/auth/login", {"username": username, "password": password})
        if code != 200:
            raise SystemExit(f"login failed: HTTP {code} {body[:120]!r}")

    def where(self) -> tuple[str, str]:
        code, body, _ = self.call("GET", "/api/health", timeout=8)
        try:
            cfg = json.loads(body)["config"]
            return cfg.get("region") or "?", cfg.get("db_role") or "?"
        except Exception:  # noqa: BLE001
            return f"http{code}", "?"


def admin_credentials() -> tuple[str, str]:
    arn = os.environ.get("ADMIN_SECRET_ARN")
    if not arn:
        raise SystemExit("ADMIN_SECRET_ARN not set (source .arn-env first)")
    out = subprocess.run(
        ["aws", "secretsmanager", "get-secret-value", "--secret-id", arn, "--region", "us-east-1",
         "--query", "SecretString", "--output", "text"],
        capture_output=True, text=True, check=True,
    ).stdout
    s = json.loads(out)
    return s.get("username", "admin"), s["password"]


def load_state(p: Path) -> dict:
    return json.loads(p.read_text()) if p.exists() else {}


def save_state(p: Path, st: dict) -> None:
    p.write_text(json.dumps(st, indent=2))
    os.chmod(p, 0o600)


def connect() -> Client:
    c = Client(SITE)
    c.login(*admin_credentials())
    return c


def cmd_setup(a, st, sp):
    if st.get("profile_id"):
        raise SystemExit(f"state already has profile {st['profile_id']}; teardown first")
    c = connect()
    name = f"DRILL {datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}"
    code, body, _ = c.call("POST", "/api/profiles/", {"name": name, "date_of_birth": "2020-01-01"})
    if code not in (200, 201):
        raise SystemExit(f"create profile failed: HTTP {code} {body[:200]!r}")
    pid = json.loads(body)["id"]
    st.update({"profile_id": pid, "profile_name": name, "created_at": now(), "site": SITE})
    save_state(sp, st)
    print(f"throwaway profile: id={pid} name={name!r}")


def cmd_writer(a, st, sp):
    pid = st.get("profile_id") or sys.exit("run setup first")
    c = connect()
    log = Path(a.log)
    stop = {"flag": False}
    signal.signal(signal.SIGTERM, lambda *_: stop.update(flag=True))
    signal.signal(signal.SIGINT, lambda *_: stop.update(flag=True))
    end = time.time() + a.duration if a.duration else None
    seq = 0
    relogins = 0
    with log.open("a") as f:
        while not stop["flag"] and (end is None or time.time() < end):
            seq += 1
            marker = f"drill-{seq:05d}-{uuid.uuid4().hex[:8]}"
            t0 = now()
            code, body, hdr = c.call("POST", f"/api/profiles/{pid}/contacts/",
                                     {"display_name": marker, "roles": "other"})
            region, role = c.where()
            if code == 401 and relogins < 20:  # region switch can lose the session
                relogins += 1
                try:
                    c.login(*admin_credentials())
                except SystemExit:
                    pass
            rec = {"seq": seq, "marker": marker, "sent": t0, "done": now(), "http": code,
                   "region": region, "db_role": role}
            if code == 201:
                rec["id"] = json.loads(body).get("id")
            f.write(json.dumps(rec) + "\n")
            f.flush()
            time.sleep(a.interval)
    print(f"writer stopped after {seq} attempts; log: {log}")


def cmd_verify(a, st, sp):
    pid = st.get("profile_id") or sys.exit("run setup first")
    c = connect()
    region, role = c.where()
    code, body, _ = c.call("GET", f"/api/profiles/{pid}/contacts/")
    if code != 200:
        raise SystemExit(f"list contacts failed: HTTP {code}")
    present = {x["display_name"] for x in json.loads(body)}
    recs = [json.loads(line) for line in Path(a.log).read_text().splitlines() if line.strip()]
    # The log is append-only and survives teardown, so it can hold records from
    # an earlier drill. Those write to a profile that no longer exists and would
    # all be reported lost. Count only records from this profile's lifetime.
    since = st.get("created_at")
    if since:
        stale = [r for r in recs if r["sent"] < since]
        if stale:
            print(f"ignoring {len(stale)} log records older than this profile ({since})")
        recs = [r for r in recs if r["sent"] >= since]
    acked = [r for r in recs if r["http"] == 201]
    lost = [r for r in acked if r["marker"] not in present]
    refused = [r for r in recs if r["http"] == 503]
    errors = [r for r in recs if r["http"] not in (201, 503)]
    print(f"site now answers from: {region} ({role})")
    print(f"attempts={len(recs)} acknowledged={len(acked)} present_now={len(acked) - len(lost)}")
    print(f"DATA LOSS (acknowledged but missing now): {len(lost)}")
    for r in lost[:20]:
        print(f"   lost seq={r['seq']} {r['marker']} acked by {r['region']}/{r['db_role']} at {r['done']}")
    print(f"refused by standby (503, expected while read-only): {len(refused)}")
    print(f"other errors (network, 5xx, 401...): {len(errors)}")
    # Timeline: contiguous runs of (http, region, role)
    runs, last = [], None
    for r in recs:
        k = (r["http"], r["region"], r["db_role"])
        if k != last:
            runs.append([k, r["sent"], r["sent"], 0])
            last = k
        runs[-1][2] = r["sent"]
        runs[-1][3] += 1
    print("timeline:")
    for (http, reg, rl), t1, t2, n in runs:
        print(f"   {t1[11:19]}-{t2[11:19]}  {n:4d} x HTTP {http:<3}  {reg}/{rl}")
    st["last_verify"] = {"at": now(), "lost": len(lost), "acked": len(acked)}
    save_state(sp, st)
    sys.exit(1 if lost else 0)


def cmd_media(a, st, sp):
    pid = st.get("profile_id") or sys.exit("run setup first")
    c = connect()
    # A 1x1 PNG with a RANDOM pixel colour. The gallery de-duplicates by content
    # hash, so identical bytes are answered with the EXISTING media id and
    # nothing is stored (the 2026-12-15 evening drill's "west photo" was never
    # stored for that reason). Each upload must be unique.
    import struct
    import zlib

    def _chunk(kind: bytes, data: bytes) -> bytes:
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    rgb = os.urandom(3)
    png = (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
        + _chunk(b"IDAT", zlib.compress(b"\x00" + rgb))
        + _chunk(b"IEND", b"")
    )
    boundary = uuid.uuid4().hex
    marker = f"drill-photo-{uuid.uuid4().hex[:8]}.png"
    payload = (
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"files\"; filename=\"{marker}\"\r\n"
        f"Content-Type: image/png\r\n\r\n"
    ).encode() + png + f"\r\n--{boundary}--\r\n".encode()
    code, body, _ = c.call("POST", f"/api/profiles/{pid}/gallery/", raw=payload,
                           ctype=f"multipart/form-data; boundary={boundary}")
    region, role = c.where()
    print(f"photo upload -> HTTP {code} on {region}/{role}")
    if code in (200, 201):
        created = json.loads(body)
        created = created[0] if isinstance(created, list) else created
        st.setdefault("media", []).append({"marker": marker, "id": created.get("id"),
                                            "region": region, "at": now()})
        save_state(sp, st)
    else:
        print(body[:300])


def cmd_media_verify(a, st, sp):
    pid = st.get("profile_id") or sys.exit("run setup first")
    c = connect()
    code, body, _ = c.call("GET", f"/api/profiles/{pid}/gallery/")
    items = json.loads(body) if code == 200 else []
    items = items if isinstance(items, list) else items.get("items", [])
    bad = 0
    for m in st.get("media", []):
        hit = [i for i in items if i.get("id") == m["id"]]
        if not hit:
            print(f"   MISSING media id={m['id']} ({m['marker']}, uploaded on {m['region']})")
            bad += 1
            continue
        url = hit[0].get("url") or ""
        if url.startswith("/"):
            url = c.site + url
        try:  # app URL needs the session cookie; it may 307 to a presigned S3 URL
            with c.opener.open(urllib.request.Request(url), timeout=30) as r:
                fcode, n = r.status, len(r.read())
        except urllib.error.HTTPError as e:
            fcode, n = e.code, 0
        except Exception:  # noqa: BLE001
            fcode, n = 0, 0
        ok = fcode == 200 and n > 0
        print(f"   media id={m['id']} row present, file -> HTTP {fcode} ({n} bytes) {'ok' if ok else 'BROKEN'}")
        bad += 0 if ok else 1
    sys.exit(1 if bad else 0)


def cmd_teardown(a, st, sp):
    pid = st.get("profile_id") or sys.exit("nothing to tear down")
    c = connect()
    code, body, hdr = c.call("POST", f"/api/profiles/{pid}/archive", timeout=120)
    token = {k.lower(): v for k, v in hdr.items()}.get("x-archive-token")
    if code != 200 or not token:
        raise SystemExit(f"archive failed: HTTP {code}")
    req = urllib.request.Request(f"{c.site}/api/profiles/{pid}", method="DELETE")
    req.add_header("X-Archive-Token", token)
    req.add_header("Origin", c.site)
    try:
        with c.opener.open(req, timeout=60) as r:
            print(f"deleted profile {pid}: HTTP {r.status} {r.read()[:200]!r}")
    except urllib.error.HTTPError as e:
        raise SystemExit(f"delete failed: HTTP {e.code} {e.read()[:200]!r}") from e
    sp.unlink(missing_ok=True)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["setup", "writer", "verify", "media", "media-verify", "teardown"])
    ap.add_argument("--state", default=str(Path.home() / "lp_drill_state.json"))
    ap.add_argument("--log", default=str(Path.home() / "lp_drill_writes.jsonl"))
    ap.add_argument("--interval", type=float, default=2.0)
    ap.add_argument("--duration", type=float, default=0)
    a = ap.parse_args()
    sp = Path(a.state)
    st = load_state(sp)
    {"setup": cmd_setup, "writer": cmd_writer, "verify": cmd_verify, "media": cmd_media,
     "media-verify": cmd_media_verify, "teardown": cmd_teardown}[a.cmd](a, st, sp)


if __name__ == "__main__":
    main()
