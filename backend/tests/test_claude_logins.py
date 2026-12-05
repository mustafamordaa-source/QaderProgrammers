"""Claude login sharing: holds, code routing, hidden admin holds, signed posts."""

from __future__ import annotations

import hashlib
import hmac
import json
from datetime import datetime, timedelta, timezone

import pytest

from app.config import settings
from app.models import ClaudeAccount, ClaudeAudit, ClaudeHold, ClaudeRelayState

SECRET = "relay-test-secret"


def _now_iso(delta_s: int = 0) -> str:
    return (datetime.now(timezone.utc) + timedelta(seconds=delta_s)).isoformat()


def _signed(client, path, payload, secret=SECRET):
    body = json.dumps(payload).encode()
    sig = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return client.post(path, content=body, headers={"X-Relay-Signature": sig, "Content-Type": "application/json"})


def _mail(account="a1", kind="login_code", code="482913", mid="m1", **extra):
    return {
        "message_id": mid,
        "account": account,
        "kind": kind,
        "code": code,
        "link": None,
        "subject": "Your Claude login code",
        "received_at": _now_iso(),
        "sent_at": _now_iso(),
        **extra,
    }


@pytest.fixture()
def relay_on(monkeypatch):
    monkeypatch.setattr(settings, "claude_relay_secret", SECRET)


@pytest.fixture()
def shown(db_session):
    """The page starts hidden from the team; these tests run with it shown."""
    db_session.add(ClaudeRelayState(id=1, alerts=[], team_visible=True))
    db_session.commit()


@pytest.fixture()
def accounts(db_session, shown):
    db_session.add_all(
        [
            ClaudeAccount(name="a1", visibility="team", sort=1, logins=[]),
            ClaudeAccount(name="a2", visibility="team", sort=2, logins=[]),
            ClaudeAccount(name="a5", visibility="admin", sort=5, logins=[]),
        ]
    )
    db_session.commit()


def _names(resp):
    return [a["name"] for a in resp.json()["accounts"]]


class TestVisibility:
    def test_members_see_team_accounts_admins_see_all(self, client, auth, accounts, alice, leader):
        assert _names(client.get("/claude/accounts", headers=auth(alice))) == ["a1", "a2"]
        assert _names(client.get("/claude/accounts", headers=auth(leader))) == ["a1", "a2", "a5"]

    def test_member_cannot_hold_admin_account(self, client, auth, accounts, alice):
        assert client.post("/claude/accounts/a5/hold", headers=auth(alice)).status_code == 404

    def test_viewer_sees_nothing(self, client, auth, accounts, db_session, alice):
        alice.roles = ["viewer"]
        db_session.commit()
        assert _names(client.get("/claude/accounts", headers=auth(alice))) == []


class TestHolds:
    def test_hold_blocks_others_and_names_the_holder(self, client, auth, accounts, alice, bob):
        r = client.post("/claude/accounts/a1/hold", headers=auth(alice))
        assert r.status_code == 200 and r.json()["hold"]["state"] == "mine"
        r = client.post("/claude/accounts/a1/hold", headers=auth(bob))
        assert r.status_code == 409 and r.json()["detail"]["by"] == "Alice"
        view = client.get("/claude/accounts", headers=auth(bob)).json()["accounts"][0]
        assert view["hold"] == {"state": "busy", "by": "Alice", "ends_at": view["hold"]["ends_at"]}

    def test_admin_hold_is_hidden_from_the_team(self, client, auth, accounts, alice, leader):
        assert client.post("/claude/accounts/a1/hold", headers=auth(leader)).status_code == 200
        r = client.post("/claude/accounts/a1/hold", headers=auth(alice))
        assert r.status_code == 409 and r.json()["detail"]["by"] is None
        view = client.get("/claude/accounts", headers=auth(alice)).json()["accounts"][0]
        assert view["hold"]["by"] is None and view["recent"] == []

    def test_hold_ends_after_its_minutes(self, client, auth, accounts, alice, bob, db_session):
        client.post("/claude/accounts/a1/hold", headers=auth(alice))
        hold = db_session.query(ClaudeHold).one()
        hold.ends_at = hold.started_at - timedelta(seconds=1)
        db_session.commit()
        assert client.post("/claude/accounts/a1/hold", headers=auth(bob)).status_code == 200

    def test_release_and_one_hold_per_person(self, client, auth, accounts, alice, bob):
        client.post("/claude/accounts/a1/hold", headers=auth(alice))
        client.post("/claude/accounts/a2/hold", headers=auth(alice))
        # Taking a2 let go of a1.
        assert client.post("/claude/accounts/a1/hold", headers=auth(bob)).status_code == 200
        client.post("/claude/accounts/a1/release", headers=auth(bob))
        assert client.post("/claude/accounts/a1/hold", headers=auth(alice)).status_code == 200

    def test_signed_in_ends_the_hold_and_shows_in_history(self, client, auth, accounts, alice, bob):
        client.post("/claude/accounts/a1/hold", headers=auth(alice))
        r = client.post("/claude/accounts/a1/signed-in", headers=auth(alice))
        assert r.json()["hold"]["state"] == "free"
        recent = client.get("/claude/accounts", headers=auth(bob)).json()["accounts"][0]["recent"]
        assert recent[0]["by"] == "Alice" and recent[0]["outcome"] == "signed_in"
        # Pressed without opening any code: the history says so.
        assert recent[0]["code_opened"] is False


class TestIngest:
    def test_off_without_secret(self, client):
        assert client.post("/claude/ingest", content=b"{}").status_code == 404

    def test_bad_signature_and_stale_post(self, client, relay_on, accounts):
        assert _signed(client, "/claude/ingest", _mail(), secret="wrong").status_code == 401
        assert _signed(client, "/claude/ingest", _mail(sent_at=_now_iso(-3600))).status_code == 401

    def test_code_goes_to_the_holder_only(self, client, auth, relay_on, accounts, alice, bob, leader):
        client.post("/claude/accounts/a1/hold", headers=auth(alice))
        r = _signed(client, "/claude/ingest", _mail())
        assert r.status_code == 201 and r.json()["to_holder"] is True
        mine = client.get("/claude/accounts", headers=auth(alice)).json()["accounts"][0]["items"]
        assert len(mine) == 1 and mine[0]["has_code"] and "code" not in mine[0]
        assert client.get("/claude/accounts", headers=auth(bob)).json()["accounts"][0]["items"] == []
        item_id = mine[0]["id"]
        assert client.post(f"/claude/items/{item_id}/reveal", headers=auth(bob)).status_code == 404
        r = client.post(f"/claude/items/{item_id}/reveal", headers=auth(alice))
        assert r.json()["code"] == "482913"
        # The admin can read it too.
        assert client.post(f"/claude/items/{item_id}/reveal", headers=auth(leader)).json()["code"] == "482913"

    def test_code_without_a_hold_is_admin_only(self, client, auth, relay_on, accounts, alice, leader):
        r = _signed(client, "/claude/ingest", _mail())
        assert r.json()["to_holder"] is False
        client.post("/claude/accounts/a1/hold", headers=auth(alice))
        # Alice took the hold after the code arrived: she does not get it.
        assert client.get("/claude/accounts", headers=auth(alice)).json()["accounts"][0]["items"] == []
        assert len(client.get("/claude/accounts", headers=auth(leader)).json()["accounts"][0]["items"]) == 1

    def test_duplicate_and_forwarding_requests(self, client, auth, relay_on, accounts, leader):
        assert _signed(client, "/claude/ingest", _mail()).status_code == 201
        assert _signed(client, "/claude/ingest", _mail()).status_code == 409
        fwd = _mail(kind="gmail_forwarding", mid="m2", code="139284756", requester="owner@example.com")
        assert _signed(client, "/claude/ingest", fwd).status_code == 201
        loose = client.get("/claude/accounts", headers=auth(leader)).json()["unassigned"]
        assert loose[0]["kind"] == "gmail_forwarding" and loose[0]["requester"] == "owner@example.com"

    def test_reveal_is_audited(self, client, auth, relay_on, accounts, alice, db_session):
        client.post("/claude/accounts/a1/hold", headers=auth(alice))
        _signed(client, "/claude/ingest", _mail())
        item_id = client.get("/claude/accounts", headers=auth(alice)).json()["accounts"][0]["items"][0]["id"]
        client.post(f"/claude/items/{item_id}/reveal", headers=auth(alice))
        actions = [a.action for a in db_session.query(ClaudeAudit).order_by(ClaudeAudit.id)]
        assert actions == ["hold", "reveal"]


class TestStatus:
    def test_usage_and_logins_show_on_the_card(self, client, auth, relay_on, accounts, alice, leader):
        payload = {
            "sent_at": _now_iso(),
            "accounts": {
                "a1": {
                    "session_pct": 41.6,
                    "session_resets_at": _now_iso(3600),
                    "weekly_pct": 73,
                    "weekly_resets_at": _now_iso(86400),
                    "logins": [{"host": "CS", "ends_at": _now_iso(30 * 86400), "level": "ok"}],
                },
                "zz": {"weekly_pct": 5},
            },
        }
        r = _signed(client, "/claude/status", payload)
        assert r.json()["updated"] == ["a1"]
        card = client.get("/claude/accounts", headers=auth(alice)).json()["accounts"][0]
        assert card["usage"]["session_pct"] == 42 and card["usage"]["weekly_pct"] == 73
        # The machines it is signed in on go to admins only.
        assert "logins" not in card
        admin_card = client.get("/claude/accounts", headers=auth(leader)).json()["accounts"][0]
        assert admin_card["logins"][0]["host"] == "CS"


class TestAdmin:
    def test_admin_adds_accounts_members_cannot(self, client, auth, shown, alice, leader):
        body = {"label": "Team 1", "visibility": "team", "sort": 1}
        assert client.put("/claude/accounts/a3", json=body, headers=auth(alice)).status_code == 403
        assert client.put("/claude/accounts/a3", json=body, headers=auth(leader)).status_code == 200
        assert _names(client.get("/claude/accounts", headers=auth(alice))) == ["a3"]
