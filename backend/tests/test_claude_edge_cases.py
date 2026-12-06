"""Claude logins: what happens when a hold goes wrong (closed browser, late
relay, someone else takes the account, two codes, limits)."""

from __future__ import annotations

import hashlib
import hmac
from datetime import datetime, timedelta, timezone

from app.models import ClaudeHold
from tests.test_claude_logins import SECRET, _mail, _now_iso, _signed, accounts, relay_on, shown  # noqa: F401


def _utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _expire(db_session, minutes_ago: float = 1):
    hold = db_session.query(ClaudeHold).order_by(ClaudeHold.id.desc()).first()
    hold.ends_at = _utcnow() - timedelta(minutes=minutes_ago)
    db_session.commit()
    return hold


def _card(client, headers, i=0):
    return client.get("/claude/accounts", headers=headers).json()["accounts"][i]


def test_late_code_goes_to_the_hold_that_just_ended(client, auth, relay_on, accounts, alice, db_session):
    client.post("/claude/accounts/a1/hold", headers=auth(alice))
    hold = _expire(db_session, minutes_ago=1)
    hold.started_at = _utcnow() - timedelta(minutes=6)
    db_session.commit()
    # Claude sent it 90 s ago, during the hold; the relay posts it a minute after the hold ended.
    r = _signed(client, "/claude/ingest", _mail(received_at=_now_iso(-90)))
    assert r.json()["to_holder"] is True
    card = _card(client, auth(alice))
    assert card["hold"]["state"] == "free" and card["last_hold"] and len(card["items"]) == 1
    assert client.post(f"/claude/items/{card['items'][0]['id']}/reveal", headers=auth(alice)).status_code == 200


def test_too_late_code_is_admin_only(client, auth, relay_on, accounts, alice, db_session):
    client.post("/claude/accounts/a1/hold", headers=auth(alice))
    _expire(db_session, minutes_ago=10)
    assert _signed(client, "/claude/ingest", _mail()).json()["to_holder"] is False
    assert _card(client, auth(alice))["items"] == []


def test_let_go_means_no_late_code(client, auth, relay_on, accounts, alice):
    client.post("/claude/accounts/a1/hold", headers=auth(alice))
    client.post("/claude/accounts/a1/release", headers=auth(alice))
    assert _signed(client, "/claude/ingest", _mail()).json()["to_holder"] is False


def test_email_after_im_signed_in_still_belongs_to_that_hold(client, auth, relay_on, accounts, leader, db_session):
    # 2026-12-06: someone asked for the link a few seconds before taking the hold and pressed
    # "I'm signed in" before the relay posted it; the hub raised "a login email arrived with no hold".
    from app.models import ClaudeRelayState

    client.post("/claude/accounts/a1/hold", headers=auth(leader))
    client.post("/claude/accounts/a1/signed-in", headers=auth(leader))
    r = _signed(client, "/claude/ingest", _mail(received_at=_now_iso(-20)))
    assert r.json()["to_holder"] is True
    db_session.expire_all()
    state = db_session.get(ClaudeRelayState, 1)
    assert not any(a["key"].startswith("no-hold-") for a in (state.alerts if state else []))


def test_email_long_after_im_signed_in_is_admin_only(client, auth, relay_on, accounts, alice, db_session):
    client.post("/claude/accounts/a1/hold", headers=auth(alice))
    client.post("/claude/accounts/a1/signed-in", headers=auth(alice))
    hold = db_session.query(ClaudeHold).one()
    hold.signed_in_at = _utcnow() - timedelta(minutes=10)
    db_session.commit()
    assert _signed(client, "/claude/ingest", _mail()).json()["to_holder"] is False


def test_link_asked_for_just_before_the_hold_goes_to_it(client, auth, relay_on, accounts, alice):
    client.post("/claude/accounts/a1/hold", headers=auth(alice))
    assert _signed(client, "/claude/ingest", _mail(received_at=_now_iso(-45))).json()["to_holder"] is True


def test_email_older_than_the_hold_never_goes_to_the_new_holder(
    client, auth, relay_on, accounts, bob, leader, db_session
):
    # The admin asked for a code, the hold ended, Bob took the account.
    client.post("/claude/accounts/a1/hold", headers=auth(leader))
    _expire(db_session, minutes_ago=0.1)
    client.post("/claude/accounts/a1/hold", headers=auth(bob))
    old = (datetime.now(timezone.utc) - timedelta(minutes=2)).isoformat()
    assert _signed(client, "/claude/ingest", _mail(received_at=old)).json()["to_holder"] is False
    assert _card(client, auth(bob))["items"] == []


def test_former_holder_keeps_own_code_until_someone_takes_the_account(
    client, auth, relay_on, accounts, alice, bob, db_session
):
    client.post("/claude/accounts/a1/hold", headers=auth(alice))
    _signed(client, "/claude/ingest", _mail())
    item_id = _card(client, auth(alice))["items"][0]["id"]
    _expire(db_session, minutes_ago=2)
    assert len(_card(client, auth(alice))["items"]) == 1
    client.post("/claude/accounts/a1/hold", headers=auth(bob))
    assert _card(client, auth(alice))["items"] == []
    assert client.post(f"/claude/items/{item_id}/reveal", headers=auth(alice)).status_code == 404
    assert _card(client, auth(bob))["items"] == []


def test_history_tells_the_outcomes_apart(client, auth, relay_on, accounts, alice, bob, carol, db_session):
    # Bob: browser closed, no code.
    client.post("/claude/accounts/a1/hold", headers=auth(bob))
    _expire(db_session, minutes_ago=20)
    # Carol: code arrived, never opened.
    client.post("/claude/accounts/a1/hold", headers=auth(carol))
    _signed(client, "/claude/ingest", _mail(mid="c1"))
    _expire(db_session, minutes_ago=20)
    # Alice: opened it, said signed in just after the hold ended.
    client.post("/claude/accounts/a1/hold", headers=auth(alice))
    _signed(client, "/claude/ingest", _mail(mid="a1"))
    item_id = _card(client, auth(alice))["items"][0]["id"]
    client.post(f"/claude/items/{item_id}/reveal", headers=auth(alice))
    _expire(db_session, minutes_ago=1)
    assert client.post("/claude/accounts/a1/signed-in", headers=auth(alice)).status_code == 200
    rows = _card(client, auth(bob))["recent"]
    assert [(r["by"], r["outcome"]) for r in rows] == [
        ("Alice", "signed_in"),
        ("Carol", "code_unopened"),
        ("Bob", "no_code"),
    ]
    assert rows[0]["code_opened"] is True


def test_signed_in_refused_once_someone_else_holds(client, auth, accounts, alice, bob, db_session):
    client.post("/claude/accounts/a1/hold", headers=auth(alice))
    _expire(db_session, minutes_ago=1)
    client.post("/claude/accounts/a1/hold", headers=auth(bob))
    assert client.post("/claude/accounts/a1/signed-in", headers=auth(alice)).status_code == 409


def test_two_codes_in_one_hold_marks_the_older_replaced(client, auth, relay_on, accounts, alice):
    client.post("/claude/accounts/a1/hold", headers=auth(alice))
    _signed(client, "/claude/ingest", _mail(mid="x1"))
    _signed(client, "/claude/ingest", _mail(mid="x2", code="111222"))
    assert [i["replaced"] for i in _card(client, auth(alice))["items"]] == [False, True]


def test_more_time_has_a_ceiling(client, auth, accounts, alice, db_session):
    client.post("/claude/accounts/a1/hold", headers=auth(alice))
    hold = db_session.query(ClaudeHold).one()
    hold.started_at = _utcnow() - timedelta(minutes=14, seconds=59)
    hold.ends_at = hold.started_at + timedelta(minutes=15)
    db_session.commit()
    r = client.post("/claude/accounts/a1/hold", headers=auth(alice))
    assert r.status_code == 409 and "at most" in r.json()["detail"]["message"]


def test_code_extends_a_running_hold(client, auth, relay_on, accounts, alice, db_session):
    client.post("/claude/accounts/a1/hold", headers=auth(alice))
    hold = db_session.query(ClaudeHold).one()
    hold.ends_at = _utcnow() + timedelta(seconds=20)
    db_session.commit()
    _signed(client, "/claude/ingest", _mail())
    db_session.refresh(hold)
    assert hold.ends_at - _utcnow() > timedelta(minutes=1)


def test_only_known_links_are_kept(client, auth, relay_on, accounts, alice):
    client.post("/claude/accounts/a1/hold", headers=auth(alice))
    bad = _mail(mid="l1", kind="login_link", code=None, link="https://evil.example/x")
    good = _mail(mid="l2", kind="login_link", code=None, link="https://claude.ai/magic-link#a")
    _signed(client, "/claude/ingest", bad)
    _signed(client, "/claude/ingest", good)
    assert [i["has_link"] for i in _card(client, auth(alice))["items"]] == [True, False]


def test_signed_list_body_is_refused(client, relay_on):
    body = b"[1, 2]"
    sig = "sha256=" + hmac.new(SECRET.encode(), body, hashlib.sha256).hexdigest()
    assert client.post("/claude/ingest", content=body, headers={"X-Relay-Signature": sig}).status_code == 422
