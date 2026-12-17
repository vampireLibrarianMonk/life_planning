#!/usr/bin/env python3
"""Exhaustive model of "who may write" across east and west.

Not production code. It explores EVERY interleaving of operator steps,
crashes, restarts and network faults for a small system, and checks:

  S1  never two regions committing at the same time
  S3  a node never commits after it has READ a record that disowns it
  L1  after faults clear, the documented operator flow (no forced repair)
      can always reach exactly one writer
  L2  after faults clear, with NO operator action, the node that owns writes
      starts committing on its own
  L3  while the double fault (record unreadable AND west unreachable) PERSISTS,
      west can still take over from a live but blind east, without any repair

The model is untimed. It checks ORDERING only; the durations (poll 1 s, lease,
drain) are chosen separately and tested live. "paused" models a process freeze
(VM pause, long GC): it resumes with stale state and no boot.

A "policy" says which protections exist. Policy P0 is production before the
owner record (it must FAIL S1: that is the 2026-12-17 drill). The mutants at
the bottom each remove one protection and must FAIL, which proves the checker
can see the failure it claims to rule out.

Run:  python3 deploy/design/owner_model.py
"""

from __future__ import annotations

import sys
from collections import deque
from dataclasses import dataclass, replace

E, W, N = "E", "W", "N"
VMAX = 5  # bound on record versions so the search terminates


@dataclass(frozen=True)
class Policy:
    name: str
    boot_read: bool = True  # primary reads the record before restoring
    poll: bool = True  # running primary re-reads the record
    health_transport: bool = True  # east can read the record via west's /api/health
    lease: bool = False  # east stops committing if the record stays unreadable; west drain waits for that
    drain: bool = True  # west waits for east to notice before committing
    record_first: bool = True  # promote writes the record BEFORE deploying west
    guard: bool = True  # promote refuses while east is committing
    standby_means_primary: bool = False  # MUTANT: "west says standby" lets east be primary


@dataclass(frozen=True)
class S:
    owner: str = E
    ver: int = 0
    env_e: str = "P"  # P = primary, S = standby (set by hold-east / reconcile)
    env_w: str = "S"
    e_mode: str = "prim"  # off prim foll wait degr
    w_mode: str = "foll"  # off prim foll wait drain
    e_seen: int = 0
    w_seen: int = 0
    blk: bool = False  # east cannot read the record in S3
    wun: bool = False  # east cannot reach west's public health
    hid: bool = False  # operator cannot see east (so the "east is down" guard is blind)
    pm: str = ""  # mode east had when it was paused
    step: str = ""  # half-finished operator step, if any


def commits_e(s):
    return s.e_mode == "prim"


def commits_w(s):
    return s.w_mode == "prim"


def read_e(s, p):
    """Record as east sees it: (owner, ver) or None."""
    if not s.blk:
        return (s.owner, s.ver)
    if p.health_transport and not s.wun and s.w_mode != "off":
        return (s.owner, s.ver)
    return None


def e_boot(s, p):
    if s.env_e == "S":
        return replace(s, e_mode="foll")
    if not p.boot_read:
        return replace(s, e_mode="prim", e_seen=s.ver)
    r = read_e(s, p)
    if r is None:
        if p.standby_means_primary and not s.wun and s.w_mode != "prim":
            return replace(s, e_mode="prim")
        return replace(s, e_mode="wait")
    return replace(s, e_mode="prim" if r[0] == E else "wait", e_seen=r[1])


def w_boot(s, p):
    if s.env_w == "S":
        return replace(s, w_mode="foll")
    if not p.boot_read:
        return replace(s, w_mode="drain", w_seen=s.ver)
    return replace(s, w_mode="drain" if s.owner == W else "wait", w_seen=s.ver)


def e_noticed(s, p):
    """May west start committing? Only if east is not committing right now.
    (A committing east that cannot read the record only stops via its lease.)"""
    return s.e_mode != "prim"


def moves(s: S, p: Policy, forced=False, repair=False):
    """Yield (label, next_state). `forced` = operator ignores guards."""
    out = []
    # ---- faults and crashes (always possible) ----
    out.append(("blackout on" if not s.blk else "blackout off", replace(s, blk=not s.blk)))
    out.append(("west unreachable" if not s.wun else "west reachable", replace(s, wun=not s.wun)))
    out.append(("east hidden" if not s.hid else "east visible", replace(s, hid=not s.hid)))
    if s.e_mode != "off":
        out.append(("east crash", replace(s, e_mode="off", pm="")))
        out.append(("east pause", replace(s, e_mode="off", pm=s.e_mode)))
    elif s.pm:
        # a frozen process resumes with stale state; its next commit must re-check
        out.append(("east unfreeze", replace(s, e_mode="chk" if s.pm in ("prim", "degr") else s.pm, pm="")))
    else:
        out.append(("east restart", e_boot(s, p)))
    if s.w_mode != "off":
        out.append(("west crash", replace(s, w_mode="off")))
    else:
        out.append(("west restart", w_boot(s, p)))
    # ---- automatic behaviour ----
    if s.e_mode == "wait" and s.env_e == "P":
        out.append(("east retries boot", e_boot(s, p)))
    if s.w_mode == "wait" and s.env_w == "P":
        out.append(("west retries boot", w_boot(s, p)))
    if p.poll:
        if s.e_mode in ("prim", "degr", "chk"):
            r = read_e(s, p)
            if r is not None:
                if r[0] != E:
                    out.append(("east poll: fenced", replace(s, e_mode="wait", e_seen=r[1])))
                else:
                    out.append(("east poll: ok", replace(s, e_mode="prim", e_seen=r[1])))
            elif p.lease and s.e_mode in ("prim", "chk"):
                out.append(("east lease expires", replace(s, e_mode="degr")))
            elif s.e_mode == "chk":
                out.append(("east cannot check: refuses", replace(s, e_mode="degr")))
        if s.w_mode == "prim" and s.owner != W:
            out.append(("west poll: fenced", replace(s, w_mode="wait", w_seen=s.ver)))
        if s.w_mode == "prim" and s.owner == W:
            out.append(("west poll: ok", replace(s, w_seen=s.ver)))
    if s.w_mode == "drain":
        ok = (not p.drain) or e_noticed(s, p)
        if ok:
            out.append(("west drain done", replace(s, w_mode="prim")))
    # ---- operator steps ----
    st = s.step
    if st == "promote1":  # record written, deploy west
        out.append(("promote: deploy west", w_boot(replace(s, env_w="P", step=""), p)))
    elif st == "promote_deployed":  # deploy-first mutant: now write the record
        if s.ver < VMAX:
            out.append(("promote: write record", replace(s, owner=W, ver=s.ver + 1, step="")))
    elif st == "freeze1":
        out.append(("freeze: west standby", w_boot(replace(s, env_w="S", step=""), p)))
    elif st == "release1":
        if not s.hid:
            out.append(("release: east primary", e_boot(replace(s, env_e="P", step=""), p)))
    else:
        guard_ok = forced or not p.guard or s.hid or s.e_mode != "prim"
        if s.owner in (E, N) and s.ver < VMAX and guard_ok:
            if p.record_first:
                out.append(("promote: write record", replace(s, owner=W, ver=s.ver + 1, step="promote1")))
            else:
                out.append(("promote: deploy west", w_boot(replace(s, env_w="P", step="promote_deployed"), p)))
        if s.owner == W and s.ver < VMAX:
            out.append(("freeze: write record N", replace(s, owner=N, ver=s.ver + 1, step="freeze1")))
        if s.owner == N and s.w_mode not in ("prim", "drain") and s.ver < VMAX:
            out.append(("release: write record E", replace(s, owner=E, ver=s.ver + 1, step="release1")))
        if s.env_e == "P" and not s.hid:  # needs east's App Runner control plane
            out.append(("hold-east", e_boot(replace(s, env_e="S"), p)))
        if s.env_w == "P" and s.owner != W:
            out.append(("demote-west", w_boot(replace(s, env_w="S"), p)))
    if repair and s.ver < VMAX:
        for o in (E, W, N):
            if o != s.owner:
                out.append((f"REPAIR: force owner {o}", replace(s, owner=o, ver=s.ver + 1, step="")))
    return out


def violations(s: S):
    v = []
    if commits_e(s) and commits_w(s):
        v.append("S1 two regions committing")
    if commits_e(s) and s.e_seen == s.ver and s.owner != E:
        v.append("S3 east commits after reading a record that disowns it")
    if commits_w(s) and s.w_seen == s.ver and s.owner != W:
        v.append("S3 west commits after reading a record that disowns it")
    return v


def explore(p: Policy, forced=False, limit=400000):
    start = S()
    seen = {start: None}
    q = deque([start])
    bad = {}
    while q and len(seen) < limit:
        s = q.popleft()
        for tag in violations(s):
            if tag not in bad:
                bad[tag] = s
        for lab, n in moves(s, p, forced=forced):
            if n not in seen:
                seen[n] = (s, lab)
                q.append(n)
    return seen, bad


def trace(seen, s):
    out = []
    while seen[s] is not None:
        s, lab = seen[s]
        out.append(lab)
    return list(reversed(out))


def clean(s):
    return replace(s, blk=False, wun=False, hid=False)


AUTO = {"east retries boot", "west retries boot", "east poll: fenced", "east poll: ok",
        "west poll: fenced", "west poll: ok", "west drain done", "east lease expires",
        "east cannot check: refuses"}
OPER = AUTO | {"promote: write record", "promote: deploy west", "freeze: write record N",
               "freeze: west standby", "release: write record E", "release: east primary",
               "hold-east", "demote-west"}
SETTLED = {"east unfreeze"}


def reaches_one_writer(c, p, allowed):
    # "One writer" must be the OWNER named in the record, committing alone. A
    # stale east still committing while west waits is not success.
    one = lambda x: (x.owner == E and commits_e(x) and not commits_w(x)) or (
        x.owner == W and commits_w(x) and not commits_e(x)
    )
    seen, q = {c}, deque([c])
    if one(c):
        return True
    while q:
        x = q.popleft()
        for lab, n in moves(x, p):
            if lab in allowed and n not in seen:
                seen.add(n)
                q.append(n)
                if one(n):
                    return True
    return False


def liveness(p: Policy, seen):
    """Start states with ver > VMAX-3 are skipped: the version bound would
    otherwise make a healthy system look stuck."""
    l1_bad = l2_bad = l3_bad = None
    for s in seen:
        if s.ver > VMAX - 3:
            continue
        c = clean(s)
        if c.e_mode == "off":
            c = e_boot(replace(c, pm=""), p)
        if c.w_mode == "off":
            c = w_boot(c, p)
        if c.e_mode == "chk":
            c = replace(c, e_mode="prim")
        owner_up = (c.owner == E and c.env_e == "P") or (c.owner == W and c.env_w == "P")
        if owner_up and l2_bad is None and not reaches_one_writer(c, p, AUTO):
            l2_bad = s
        if l1_bad is None and not reaches_one_writer(c, p, OPER):
            l1_bad = s
        # L3: faults stay on; only the operator and automatic moves, no toggles
        if s.blk and s.wun and s.owner == E and s.env_w == "S" and s.w_mode == "foll" and l3_bad is None:
            x = replace(s, hid=True)
            if x.e_mode in ("prim", "chk") and not reaches_one_writer_after_promote(x, p):
                l3_bad = s
    return l1_bad, l2_bad, l3_bad


def reaches_one_writer_after_promote(s, p):
    """Persistent double fault (faults never clear), live east the operator cannot
    see. The operator promotes. West must end up the only writer, and on EVERY
    path to that state no two regions may commit (S1)."""
    start = None
    for lab, n in moves(s, p, forced=False):
        if lab == "promote: write record":
            start = n
    if start is None:
        return False
    allowed = OPER | {"east unfreeze"}
    seen, q = {start}, deque([start])
    ok = False
    while q:
        x = q.popleft()
        if commits_e(x) and commits_w(x):
            return False  # two writers on the way: not acceptable
        if x.owner == W and commits_w(x) and not commits_e(x) and x.blk and x.wun:
            ok = True
        for lab, n in moves(x, p):
            if lab in allowed and n not in seen:
                seen.add(n)
                q.append(n)
    return ok


POLICIES = [
    Policy("P0 production before the record", boot_read=False, poll=False, health_transport=False, drain=False),
    Policy("P1 record at boot only", poll=False, drain=False),
    Policy("P2 + runtime poll + drain, no lease"),
    Policy("P3 + lease (east refuses when blind)", lease=True),
    Policy("P4 lease, NO web-health fallback", lease=True, health_transport=False),
]
MUTANTS = [
    (Policy("M1 deploy west before the record", record_first=False, lease=True), False),
    (Policy("M2 no drain before west commits", drain=False, lease=True), False),
    (Policy("M3 'west says standby' lets east be primary", standby_means_primary=True, lease=True), False),
    (Policy("M4 no runtime poll, no lease, operator forces", poll=False), True),
    (Policy("M5 lease but east never re-checks after a freeze", lease=True, poll=False), False),
]


def main() -> int:
    print(f"{'policy':50} {'states':>7}  S1   S3   L1   L2   L3")
    results = {}
    for p, forced in [(p, False) for p in POLICIES] + MUTANTS:
        seen, bad = explore(p, forced=forced)
        l1, l2, l3 = liveness(p, seen)
        flag = lambda b: "FAIL" if b else " ok "
        s3 = any(k.startswith("S3") for k in bad)
        print(f"{p.name:50} {len(seen):7}  {flag('S1 two regions committing' in bad)} {flag(s3)} "
              f"{flag(l1)} {flag(l2)} {flag(l3)}")
        results[p.name] = (seen, bad, l1, l2, l3)
    print()
    for name, (seen, bad, l1, l2, l3) in results.items():
        for tag, s in bad.items():
            print(f"[{name}] {tag}\n   shortest trace: " + " -> ".join(trace(seen, s)))
        if l1:
            print(f"[{name}] L1 stuck state: {l1}")
        if l2:
            print(f"[{name}] L2 no auto progress from: {l2}")
        if l3:
            print(f"[{name}] L3 west cannot take over from a blind live east: {l3}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
