"""Claude logins: relay heartbeat and alerts, and the suggested account."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.config import settings
from app.models import ClaudeAccount, ClaudeHold, ClaudeRelayState
from app.routers import claude as claude_router
from tests.test_claude_logins import _mail, _now_iso, _signed, accounts, relay_on, shown  # noqa: F401


def _utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None)


class TestHeartbeat:
    def test_heartbeat_marks_the_relay_alive(self, client, auth, relay_on, accounts, alice):
        assert client.get("/claude/accounts", headers=auth(alice)).json()["relay"]["seen_at"] is None
        assert _signed(client, "/claude/heartbeat", {"sent_at": _now_iso()}).status_code == 200
        relay = client.get("/claude/accounts", headers=auth(alice)).json()["relay"]
        assert relay["seen_at"] and relay["silent"] is False

    def test_silent_relay_alerts_once_and_shows_to_everyone(
        self, client, auth, relay_on, accounts, alice, leader, db_session
    ):
        _signed(client, "/claude/heartbeat", {"sent_at": _now_iso()})
        state = db_session.get(ClaudeRelayState, 1)
        state.heartbeat_at = _utcnow() - timedelta(minutes=settings.claude_relay_silent_minutes + 1)
        db_session.commit()
        assert client.get("/claude/accounts", headers=auth(alice)).json()["relay"]["silent"] is True
        assert claude_router.watch(db_session)["alerts"] == 1
        assert claude_router.watch(db_session)["alerts"] == 0
        alerts = client.get("/claude/accounts", headers=auth(leader)).json()["alerts"]
        assert alerts[0]["key"] == "relay-silent"
        assert "alerts" not in client.get("/claude/accounts", headers=auth(alice)).json()
        # Back again: one "back" alert.
        _signed(client, "/claude/heartbeat", {"sent_at": _now_iso()})
        assert claude_router.watch(db_session)["alerts"] == 1


class TestAlerts:
    def test_login_email_without_a_hold_alerts(self, client, auth, relay_on, accounts, leader):
        _signed(client, "/claude/ingest", _mail())
        keys = [a["key"] for a in client.get("/claude/accounts", headers=auth(leader)).json()["alerts"]]
        assert keys and keys[0].startswith("no-hold-")

    def test_parser_miss_alerts(self, client, auth, relay_on, accounts, leader):
        _signed(client, "/claude/ingest", _mail(kind="parser_miss", code=None, subject="Sign in to Claude"))
        alerts = client.get("/claude/accounts", headers=auth(leader)).json()["alerts"]
        assert alerts[0]["key"].startswith("parser-miss-") and "format" in alerts[0]["text"]

    def test_email_updates_last_relayed_for_admins_only(self, client, auth, relay_on, accounts, alice, leader):
        _signed(client, "/claude/ingest", _mail())
        assert client.get("/claude/accounts", headers=auth(leader)).json()["accounts"][0]["last_relayed_at"]
        assert client.get("/claude/accounts", headers=auth(alice)).json()["accounts"][0]["last_relayed_at"] is None

    def _empty_holds(self, client, auth, db_session, people):
        for person in people:
            client.post("/claude/accounts/a1/hold", headers=auth(person))
            hold = db_session.query(ClaudeHold).order_by(ClaudeHold.id.desc()).first()
            hold.started_at = _utcnow() - timedelta(minutes=10)
            hold.ends_at = _utcnow() - timedelta(minutes=1)
            db_session.commit()

    def test_three_empty_holds_by_two_people_alert(self, client, auth, accounts, alice, bob, db_session):
        self._empty_holds(client, auth, db_session, (alice, bob, alice))
        assert claude_router.watch(db_session)["alerts"] == 1
        assert claude_router.watch(db_session)["alerts"] == 0

    def test_one_person_retrying_does_not_alert(self, client, auth, accounts, alice, db_session):
        # A browser already signed in to Claude gets no email: not a forwarding problem.
        self._empty_holds(client, auth, db_session, (alice, alice, alice))
        assert claude_router.watch(db_session)["alerts"] == 0

    def test_two_empty_holds_are_not_enough(self, client, auth, accounts, alice, bob, db_session):
        self._empty_holds(client, auth, db_session, (alice, bob))
        assert claude_router.watch(db_session)["alerts"] == 0

    def test_an_email_relayed_meanwhile_proves_forwarding(
        self, client, auth, relay_on, accounts, alice, bob, db_session
    ):
        self._empty_holds(client, auth, db_session, (alice, bob))
        account = db_session.query(ClaudeAccount).filter_by(name="a1").one()
        account.last_relayed_at = _utcnow() - timedelta(minutes=5)
        db_session.commit()
        self._empty_holds(client, auth, db_session, (alice,))
        assert claude_router.watch(db_session)["alerts"] == 0

    def test_a_signed_in_hold_breaks_the_empty_streak(self, client, auth, accounts, alice, bob, db_session):
        client.post("/claude/accounts/a1/hold", headers=auth(alice))
        client.post("/claude/accounts/a1/signed-in", headers=auth(alice))
        client.post("/claude/accounts/a1/hold", headers=auth(bob))
        hold = db_session.query(ClaudeHold).order_by(ClaudeHold.id.desc()).first()
        hold.ends_at = _utcnow() - timedelta(minutes=1)
        db_session.commit()
        assert claude_router.watch(db_session)["alerts"] == 0


class TestSuggestion:
    def _usage(self, client, payload):
        return _signed(client, "/claude/status", {"sent_at": _now_iso(), "accounts": payload})

    def test_suggests_the_free_account_with_most_room(self, client, auth, relay_on, accounts, alice, bob):
        later = (datetime.now(timezone.utc) + timedelta(days=2)).isoformat()
        self._usage(client, {
            "a1": {"weekly_pct": 70, "weekly_resets_at": later, "session_pct": 10},
            "a2": {"weekly_pct": 20, "weekly_resets_at": later, "session_pct": 30},
        })
        assert client.get("/claude/accounts", headers=auth(alice)).json()["suggested"] == "a2"
        client.post("/claude/accounts/a2/hold", headers=auth(bob))
        assert client.get("/claude/accounts", headers=auth(alice)).json()["suggested"] == "a1"

    def test_full_accounts_are_never_suggested_and_warn(self, client, auth, relay_on, accounts, alice):
        later = (datetime.now(timezone.utc) + timedelta(days=2)).isoformat()
        self._usage(client, {
            "a1": {"weekly_pct": 95, "weekly_resets_at": later},
            "a2": {"weekly_pct": 85, "weekly_resets_at": later},
        })
        data = client.get("/claude/accounts", headers=auth(alice)).json()
        assert data["suggested"] == "a2"
        assert data["accounts"][1]["near_limit"] is True

    def test_a_passed_reset_counts_as_zero(self, client, auth, relay_on, accounts, alice):
        past = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
        self._usage(client, {"a1": {"weekly_pct": 99, "weekly_resets_at": past}})
        card = client.get("/claude/accounts", headers=auth(alice)).json()["accounts"][0]
        assert card["usage"]["weekly_pct"] == 0 and card["near_limit"] is False

    def test_stale_usage_is_flagged(self, client, auth, relay_on, accounts, alice, db_session):
        self._usage(client, {"a1": {"weekly_pct": 10}})
        account = db_session.query(ClaudeAccount).filter_by(name="a1").one()
        account.status_at = _utcnow() - timedelta(hours=settings.claude_usage_stale_hours + 1)
        db_session.commit()
        assert client.get("/claude/accounts", headers=auth(alice)).json()["accounts"][0]["usage"]["stale"] is True
