"""Email Center: a send must never go out twice, even if this server loses
write access in the middle of it (a fenced container during a deploy, or a
region that is not the owner). Reproduced as a real bug in Drill C, 2026-12-18:
the old code committed only after SES accepted the mail, so a refused commit
rolled back the idempotency key and the retry mailed the recipient again."""

import pytest
from sqlalchemy import event

from tests.test_email_center import (
    _draft,
    _family_contact,
    _objective,
    _verified_method_id,
    ctx,  # noqa: F401  (pytest fixture, used by name)
)

# ruff: noqa: F811  (test arguments named `ctx` receive the imported fixture)


class _Spy:
    _from = "spy@example.com"

    def __init__(self):
        self.sent = []

    def send(self, to, subject, body):
        self.sent.append(to)
        return {"backend": "ses", "provider_id": f"m-{len(self.sent)}"}


def _setup(ctx, monkeypatch):
    import notify

    c = _family_contact(ctx)
    mid = _verified_method_id(ctx, c.id)
    d = _draft(ctx, mid, fact_ids=[_objective(ctx).id])
    spy = _Spy()
    monkeypatch.setattr(notify, "get_email_sender", lambda: spy)
    return d, spy, type("R", (), {"base_url": "http://localhost/"})()


def _send(ctx, d, req):
    from schemas import SendRequest

    return ctx["routes"].send_draft(
        ctx["a"],
        d.id,
        SendRequest(confirm=True),
        request=req,
        db=ctx["db"],
        current_user=ctx["admin"],
    )


def test_no_mail_leaves_when_the_server_cannot_write(ctx, monkeypatch):
    import writefence

    d, spy, req = _setup(ctx, monkeypatch)
    db = ctx["db"]

    @event.listens_for(db, "before_commit")
    def refuse(session):
        raise writefence.WriteFencedError(1)

    with pytest.raises(writefence.WriteFencedError):
        _send(ctx, d, req)
    event.remove(db, "before_commit", refuse)
    db.rollback()
    assert spy.sent == []  # the claim could not be recorded, so nothing was sent


def test_retry_after_losing_write_access_mid_send_does_not_resend(ctx, monkeypatch):
    import writefence

    d, spy, req = _setup(ctx, monkeypatch)
    db = ctx["db"]
    state = {"commits": 0}

    @event.listens_for(db, "before_commit")
    def refuse_after_claim(session):
        state["commits"] += 1
        if spy.sent:  # the mail has left; now this server is fenced
            raise writefence.WriteFencedError(1)

    with pytest.raises(writefence.WriteFencedError):
        _send(ctx, d, req)  # final commit (draft status) is refused
    event.remove(db, "before_commit", refuse_after_claim)
    db.rollback()
    _send(ctx, d, req)  # the client retries once a writable server answers
    assert spy.sent == ["grandma@example.com"], f"sent {len(spy.sent)} times"
