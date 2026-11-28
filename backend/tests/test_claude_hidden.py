"""Claude logins: hidden from the team until an admin shows the page."""

from __future__ import annotations

import pytest

from app.models import ClaudeAccount, ClaudeAudit, ClaudeRelayState
from tests.test_claude_logins import _mail, _now_iso, _signed, relay_on  # noqa: F401


@pytest.fixture()
def hidden_accounts(db_session):
    db_session.add_all(
        [
            ClaudeAccount(name="a1", visibility="team", sort=1, logins=[]),
            ClaudeAccount(name="a5", visibility="admin", sort=5, logins=[]),
        ]
    )
    db_session.commit()


def _visible(client, headers):
    return client.get("/claude/visibility", headers=headers).json()


def test_hidden_by_default_for_members(client, auth, relay_on, hidden_accounts, alice):
    member = auth(alice)
    assert _visible(client, member) == {"visible": False}
    # An email waits for the admin; the member cannot reach it either.
    item_id = _signed(client, "/claude/ingest", _mail()).json()["id"]
    assert client.get("/claude/accounts", headers=member).status_code == 404
    for path in (
        "/claude/accounts/a1/hold",
        "/claude/accounts/a1/release",
        "/claude/accounts/a1/signed-in",
        f"/claude/items/{item_id}/reveal",
    ):
        assert client.post(path, headers=member).status_code == 404, path


def test_visibility_needs_a_login(client):
    assert client.get("/claude/visibility").status_code == 401


def test_admin_uses_everything_while_hidden(client, auth, relay_on, hidden_accounts, leader):
    admin = auth(leader)
    r = client.get("/claude/accounts", headers=admin)
    assert r.status_code == 200 and r.json()["team_visible"] is False
    assert [a["name"] for a in r.json()["accounts"]] == ["a1", "a5"]
    assert client.post("/claude/accounts/a1/hold", headers=admin).status_code == 200
    item_id = _signed(client, "/claude/ingest", _mail()).json()["id"]
    assert client.post(f"/claude/items/{item_id}/reveal", headers=admin).json()["code"] == "482913"
    assert client.post("/claude/accounts/a1/signed-in", headers=admin).status_code == 200
    assert client.post("/claude/accounts/a1/release", headers=admin).status_code == 200


def test_machine_endpoints_work_while_hidden(client, relay_on, hidden_accounts, db_session):
    assert _signed(client, "/claude/ingest", _mail()).status_code == 201
    assert _signed(client, "/claude/heartbeat", {"sent_at": _now_iso()}).status_code == 200
    r = _signed(client, "/claude/status", {"sent_at": _now_iso(), "accounts": {"a1": {"weekly_pct": 12}}})
    assert r.json()["updated"] == ["a1"]
    # The relay made the state row; the page is still hidden.
    assert db_session.get(ClaudeRelayState, 1).team_visible is False


def test_admin_shows_it_and_hides_it_again(client, auth, hidden_accounts, alice, leader, db_session):
    admin, member = auth(leader), auth(alice)
    r = client.put("/claude/visibility", json={"visible": True}, headers=admin)
    assert r.status_code == 200 and r.json() == {"visible": True}
    assert _visible(client, member) == {"visible": True}
    r = client.get("/claude/accounts", headers=member)
    assert r.status_code == 200 and [a["name"] for a in r.json()["accounts"]] == ["a1"]
    assert "team_visible" not in r.json()
    assert client.post("/claude/accounts/a1/hold", headers=member).status_code == 200
    # Showing it twice records one change.
    client.put("/claude/visibility", json={"visible": True}, headers=admin)
    assert client.put("/claude/visibility", json={"visible": False}, headers=admin).json() == {"visible": False}
    assert client.get("/claude/accounts", headers=member).status_code == 404
    actions = [a.action for a in db_session.query(ClaudeAudit).order_by(ClaudeAudit.id)]
    assert actions == ["show", "hold", "hide"]


def test_member_cannot_toggle(client, auth, hidden_accounts, alice):
    member = auth(alice)
    assert client.put("/claude/visibility", json={"visible": True}, headers=member).status_code == 403
    assert _visible(client, member) == {"visible": False}
