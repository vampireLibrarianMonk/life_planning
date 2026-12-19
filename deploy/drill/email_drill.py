#!/usr/bin/env python3
"""S21/S22 drill helper: email events from a promoted west, and standby logout.

Steps (run in order, each prints what to do next):
  contact   add a contact with the owner's verified address to the throwaway
            profile and start email verification (a 6-digit code is emailed)
  confirm CODE   enter that code
  send TAG  draft + send one Family update to that contact; record its message id
  status    show every drill message's status (submitted / delivered / ...)
  wait TAG  poll one message (one login) until its status leaves submitted
  logout    log in, keep a copy of the cookie, log out, then check the copy

Uses the public site and the throwaway profile from drill.py (state file).
"""

import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import drill  # noqa: E402

STATE = Path(os.path.expanduser("~/lp_drill_state.json"))
TO = os.environ.get("LP_DRILL_EMAIL", "pmflani@gmail.com")


def st():
    return json.loads(STATE.read_text())


def save(s):
    STATE.write_text(json.dumps(s, indent=2))
    os.chmod(STATE, 0o600)


_CLIENT = None


def c():
    """One login per process. The app allows 10 logins per 5 minutes per user,
    and polling with a fresh login each time hit that limit (2026-12-19)."""
    global _CLIENT
    if _CLIENT is None:
        _CLIENT = drill.connect()
    return _CLIENT


def cmd_wait(tag, timeout_s=300):
    """Poll one message until its status leaves 'submitted' (single login)."""
    import time

    s, cl = st(), c()
    ids = [m["id"] for m in s["email_drill"]["messages"] if m["tag"] == tag]
    if not ids:
        sys.exit(f"no message tagged {tag}")
    t0 = time.time()
    while time.time() - t0 < timeout_s:
        code, body, _ = cl.call("GET", f"/api/profiles/{s['profile_id']}/email/messages")
        if code == 200:
            row = next((m for m in json.loads(body) if m["id"] == ids[-1]), {})
            if row.get("status") not in (None, "submitted", "queued"):
                print(f"{tag}: status={row['status']} after {time.time() - t0:.0f}s")
                return
        time.sleep(10)
    print(f"{tag}: still not delivered after {timeout_s}s")


def where(cl):
    r, role = cl.where()
    return f"{r}/{role}"


def cmd_contact():
    s, cl = st(), c()
    pid = s["profile_id"]
    code, body, _ = cl.call(
        "POST",
        f"/api/profiles/{pid}/contacts/",
        {"display_name": "Drill email recipient", "roles": "family", "relationship_subtype": "father",
         "methods": [{"channel": "email", "address": TO}]},
    )
    if code != 201:
        sys.exit(f"create contact: HTTP {code} {body[:200]!r}")
    contact = json.loads(body)
    method = next(m for m in contact["methods"] if m["channel"] == "email")
    code, body, _ = cl.call("POST", f"/api/profiles/{pid}/contacts/{contact['id']}/methods/{method['id']}/verify/start")
    print(f"verify/start -> HTTP {code} on {where(cl)}: {body[:160]!r}")
    s["email_drill"] = {"contact_id": contact["id"], "method_id": method["id"], "messages": []}
    save(s)
    print(f"A 6-digit code was emailed to {TO}. Next: confirm CODE")


def cmd_confirm(code_str):
    s, cl = st(), c()
    e = s["email_drill"]
    code, body, _ = cl.call(
        "POST",
        f"/api/profiles/{s['profile_id']}/contacts/{e['contact_id']}/methods/{e['method_id']}/verify/confirm",
        {"code": code_str},
    )
    print(f"verify/confirm -> HTTP {code}: {body[:160]!r}")


def cmd_send(tag):
    s, cl = st(), c()
    e, pid = s["email_drill"], s["profile_id"]
    code, body, _ = cl.call(
        "POST",
        f"/api/profiles/{pid}/email/drafts",
        {"recipient_method_ids": [e["method_id"]], "template_key": "family_update",
         "subject": f"Life Plan failover drill: {tag}", "note": f"Test email from the failover drill ({tag}). No action needed."},
    )
    if code != 201:
        sys.exit(f"create draft: HTTP {code} {body[:300]!r}")
    did = json.loads(body)["id"]
    code, body, _ = cl.call("POST", f"/api/profiles/{pid}/email/drafts/{did}/send", {"confirm": True})
    print(f"send ({tag}) -> HTTP {code} on {where(cl)}: {body[:300]!r}")
    if code == 200:
        for m in json.loads(body)["messages"]:
            e["messages"].append({"tag": tag, "id": m["id"], "region": where(cl), "provider_id": m.get("provider_id")})
        save(s)


def cmd_status():
    s, cl = st(), c()
    code, body, _ = cl.call("GET", f"/api/profiles/{s['profile_id']}/email/messages")
    if code != 200:
        sys.exit(f"list messages: HTTP {code} {body[:200]!r}")
    rows = {m["id"]: m for m in json.loads(body)}
    for m in s["email_drill"]["messages"]:
        r = rows.get(m["id"], {})
        print(f"  {m['tag']:12} sent on {m['region']:20} status={r.get('status')}  provider_id={m.get('provider_id')}")


def cmd_logout():
    cl = c()  # logged in
    jar_copy = [ck for ck in cl.jar]
    code, _, _ = cl.call("GET", "/api/auth/me")
    print(f"before logout: /me -> {code} on {where(cl)}")
    code, _, _ = cl.call("POST", "/api/auth/logout")
    print(f"logout -> {code} on {where(cl)}")
    other = drill.Client(drill.SITE)
    for ck in jar_copy:
        other.jar.set_cookie(ck)
    code, _, _ = other.call("GET", "/api/auth/me")
    print(f"a COPY of the logged-out cookie: /me -> {code} on {where(other)}  (want 401)")


if __name__ == "__main__":
    a = sys.argv[1:]
    {"contact": lambda: cmd_contact(), "confirm": lambda: cmd_confirm(a[1]), "send": lambda: cmd_send(a[1]),
     "status": lambda: cmd_status(), "logout": lambda: cmd_logout(),
     "wait": lambda: cmd_wait(a[1])}[a[0]]()
