"""Claude logins v2: account emails, the Fable week, who is using an account,
admin-only machine list, and when the relay may tell Telegram."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.config import settings
from app.models import ClaudeAccount, ClaudeHold
from tests.test_claude_logins import _mail, _now_iso, _signed, accounts, relay_on, shown  # noqa: F401


def _card(client, auth, user, name="a1"):
    cards = client.get("/claude/accounts", headers=auth(user)).json()["accounts"]
    return next(c for c in cards if c["name"] == name)


def _sign_in(client, auth, user, name="a1"):
    assert client.post(f"/claude/accounts/{name}/hold", headers=auth(user)).status_code == 200
    assert client.post(f"/claude/accounts/{name}/signed-in", headers=auth(user)).status_code == 200


class TestEmail:
    def test_admin_sets_email_everyone_who_sees_the_account_reads_it(self, client, auth, accounts, alice, leader):
        body = {"label": None, "visibility": "team", "sort": 1, "email": "team-one@example.com"}
        assert client.put("/claude/accounts/a1", json=body, headers=auth(alice)).status_code == 403
        r = client.put("/claude/accounts/a1", json=body, headers=auth(leader))
        assert r.status_code == 200 and r.json()["email"] == "team-one@example.com"
        assert _card(client, auth, alice)["email"] == "team-one@example.com"
        assert _card(client, auth, leader)["email"] == "team-one@example.com"

    def test_email_kept_when_left_out_cleared_when_empty(self, client, auth, accounts, leader):
        client.put("/claude/accounts/a1", json={"visibility": "team", "email": "x@example.com"}, headers=auth(leader))
        client.put("/claude/accounts/a1", json={"visibility": "team", "sort": 3}, headers=auth(leader))
        assert _card(client, auth, leader)["email"] == "x@example.com"
        client.put("/claude/accounts/a1", json={"visibility": "team", "email": ""}, headers=auth(leader))
        assert _card(client, auth, leader)["email"] is None

    def test_bad_email_refused(self, client, auth, accounts, leader):
        r = client.put("/claude/accounts/a1", json={"visibility": "team", "email": "not an email"}, headers=auth(leader))
        assert r.status_code == 422

    def test_member_does_not_see_admin_account_email(self, client, auth, accounts, alice, leader):
        client.put("/claude/accounts/a5", json={"visibility": "admin", "email": "own@example.com"}, headers=auth(leader))
        cards = client.get("/claude/accounts", headers=auth(alice)).json()["accounts"]
        assert all(c["email"] != "own@example.com" for c in cards)


class TestLogins:
    def test_members_get_no_server_list_admins_do(self, client, auth, relay_on, accounts, alice, leader):
        payload = {"sent_at": _now_iso(), "accounts": {"a1": {"logins": [{"host": "GPU-1", "level": "ok"}]}}}
        _signed(client, "/claude/status", payload)
        member = client.get("/claude/accounts", headers=auth(alice)).json()["accounts"]
        assert all("logins" not in c for c in member)
        assert _card(client, auth, leader)["logins"][0]["host"] == "GPU-1"


class TestUsing:
    def test_sign_in_shows_with_an_estimated_end(self, client, auth, accounts, alice, bob):
        _sign_in(client, auth, alice)
        using = _card(client, auth, bob)["using"]
        assert [u["by"] for u in using] == ["Alice"] and using[0]["mine"] is False
        start = datetime.fromisoformat(using[0]["signed_in_at"].replace("Z", "+00:00"))
        end = datetime.fromisoformat(using[0]["ends_about"].replace("Z", "+00:00"))
        assert end - start == timedelta(days=settings.claude_member_login_days)
        assert _card(client, auth, alice)["using"][0]["mine"] is True

    def test_a_hold_without_sign_in_is_not_listed(self, client, auth, accounts, alice, bob):
        client.post("/claude/accounts/a1/hold", headers=auth(alice))
        assert _card(client, auth, bob)["using"] == []

    def test_newer_sign_in_replaces_the_older_entry(self, client, auth, accounts, alice, bob, db_session):
        _sign_in(client, auth, alice)
        first = db_session.query(ClaudeHold).one()
        first.signed_in_at = first.signed_in_at - timedelta(days=3)
        db_session.commit()
        _sign_in(client, auth, alice)
        using = _card(client, auth, bob)["using"]
        assert len(using) == 1 and using[0]["by"] == "Alice"
        newest = max(h.signed_in_at for h in db_session.query(ClaudeHold))
        assert using[0]["signed_in_at"] == newest.isoformat() + "Z"

    def test_estimated_end_passed_drops_the_entry(self, client, auth, accounts, alice, bob, db_session):
        _sign_in(client, auth, alice)
        hold = db_session.query(ClaudeHold).one()
        hold.signed_in_at = hold.signed_in_at - timedelta(days=settings.claude_member_login_days + 1)
        db_session.commit()
        assert _card(client, auth, bob)["using"] == []

    def test_admin_sign_in_hidden_from_team_shown_to_admins(self, client, auth, accounts, alice, leader):
        _sign_in(client, auth, leader)
        assert _card(client, auth, alice)["using"] == []
        mine = _card(client, auth, leader)["using"]
        assert len(mine) == 1 and mine[0]["mine"] is True and mine[0]["hidden"] is True

    def test_admin_sees_team_sign_ins(self, client, auth, accounts, alice, leader):
        _sign_in(client, auth, alice)
        assert [u["by"] for u in _card(client, auth, leader)["using"]] == ["Alice"]

    def test_no_way_to_take_yourself_off_the_list(self, client, auth, accounts, alice):
        _sign_in(client, auth, alice)
        assert client.post("/claude/accounts/a1/signed-out", headers=auth(alice)).status_code in (404, 405)
        client.post("/claude/accounts/a1/release", headers=auth(alice))
        assert [u["by"] for u in _card(client, auth, alice)["using"]] == ["Alice"]


class TestNotifyAdmin:
    def test_member_hold_keeps_the_code_off_telegram(self, client, auth, relay_on, accounts, alice):
        client.post("/claude/accounts/a1/hold", headers=auth(alice))
        r = _signed(client, "/claude/ingest", _mail())
        assert r.json()["to_holder"] is True and r.json()["notify_admin"] is False

    def test_no_hold_tells_the_admin(self, client, relay_on, accounts):
        assert _signed(client, "/claude/ingest", _mail()).json()["notify_admin"] is True

    def test_admin_hold_tells_the_admin(self, client, auth, relay_on, accounts, leader):
        client.post("/claude/accounts/a1/hold", headers=auth(leader))
        r = _signed(client, "/claude/ingest", _mail())
        assert r.json()["to_holder"] is True and r.json()["notify_admin"] is True

    def test_non_login_mail_tells_the_admin_even_with_a_member_hold(self, client, auth, relay_on, accounts, alice):
        client.post("/claude/accounts/a1/hold", headers=auth(alice))
        for i, kind in enumerate(("gmail_forwarding", "parser_miss", "notice")):
            r = _signed(client, "/claude/ingest", _mail(kind=kind, mid=f"n{i}", code=None))
            assert r.status_code == 201 and r.json()["notify_admin"] is True, kind

    def test_unknown_account_tells_the_admin(self, client, relay_on, accounts):
        assert _signed(client, "/claude/ingest", _mail(account="zz")).json()["notify_admin"] is True


class TestFable:
    def _usage(self, client, payload):
        return _signed(client, "/claude/status", {"sent_at": _now_iso(), "accounts": payload})

    def test_fable_shows_on_the_card(self, client, auth, relay_on, accounts, alice, db_session):
        later = (datetime.now(timezone.utc) + timedelta(days=2)).isoformat()
        self._usage(client, {"a1": {"fable_pct": 33.4, "fable_resets_at": later}})
        usage = _card(client, auth, alice)["usage"]
        assert usage["fable_pct"] == 33 and usage["fable_resets_at"].endswith("Z")
        assert db_session.query(ClaudeAccount).filter_by(name="a1").one().fable_pct == 33

    def test_passed_fable_reset_counts_as_zero(self, client, auth, relay_on, accounts, alice):
        past = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
        self._usage(client, {"a1": {"fable_pct": 97, "fable_resets_at": past}})
        card = _card(client, auth, alice)
        assert card["usage"]["fable_pct"] == 0 and card["near_limit"] is False

    def test_full_fable_week_is_not_suggested_and_warns(self, client, auth, relay_on, accounts, alice):
        later = (datetime.now(timezone.utc) + timedelta(days=2)).isoformat()
        self._usage(client, {
            "a1": {"weekly_pct": 10, "weekly_resets_at": later, "session_pct": 5,
                   "fable_pct": 95, "fable_resets_at": later},
            "a2": {"weekly_pct": 40, "weekly_resets_at": later, "session_pct": 5},
        })
        data = client.get("/claude/accounts", headers=auth(alice)).json()
        assert data["suggested"] == "a2"
        assert data["accounts"][0]["near_limit"] is True

    def test_fable_counts_in_the_score(self, client, auth, relay_on, accounts, alice):
        later = (datetime.now(timezone.utc) + timedelta(days=2)).isoformat()
        self._usage(client, {
            "a1": {"weekly_pct": 10, "weekly_resets_at": later, "session_pct": 5,
                   "fable_pct": 60, "fable_resets_at": later},
            "a2": {"weekly_pct": 40, "weekly_resets_at": later, "session_pct": 5},
        })
        assert client.get("/claude/accounts", headers=auth(alice)).json()["suggested"] == "a2"
