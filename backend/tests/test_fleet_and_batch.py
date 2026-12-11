"""The fleet view (POST/GET /claude/fleet and the seat label on claimed tasks),
the stale-claim filter (G4), the dry run (G9) and the status batch (G11)."""

from __future__ import annotations

from datetime import timedelta

import pytest

from app.config import settings
from app.models import ClaudeFleetSnapshot, Notification, Task, TaskEvent, utcnow
from tests.test_claude_logins import SECRET, _now_iso, _signed, relay_on  # noqa: F401
from tests.test_review_bot import (  # noqa: F401
    NOTE,
    SENDBACK,
    _import,
    _work,
    admin_h,
    agent_a,
    agent_b,
    in_review,
    lead_bot,
    reviewer_id,
    worker_id,
)

DRY = {"X-Dry-Run": "1"}


def _fleet(**extra):
    payload = {
        "sent_at": _now_iso(),
        "mode": {"mode": "default", "why": "room is normal", "since": "2026-12-12T08:00:00Z",
                 "forced_until": None},
        "seats": [
            {"name": "a", "server": "cs", "role": "worker-be", "state": "run", "account": "a3",
             "mode": "default", "task": "feat/x", "progress_at": "2026-12-12T09:00:00Z", "owner": "lead",
             "reach": {"message": "task comment", "logs": "supervisor.log"}, "hub_agent": "cs-agent-a",
             "aliases": ["hub-agent-a", "cs-agent-a"]},
            {"name": "d", "server": "cs", "role": "reviewer", "state": "up", "account": "a2",
             "mode": "default(park)", "hub_agent": "cs-agent-d"},
            {"name": "video-decider", "server": "gpu-1", "role": "video-decider", "state": "timer",
             "account": "-", "mode": "default"},
        ],
        "unregistered": 2,
    }
    payload.update(extra)
    return payload


def _counts(db):
    return db.query(TaskEvent).count(), db.query(Notification).count()


# --- fleet push and read -------------------------------------------------------


class TestFleetPush:
    def test_unsigned_or_without_secret_is_refused(self, client, monkeypatch):
        monkeypatch.setattr(settings, "claude_relay_secret", "")
        assert _signed(client, "/claude/fleet", _fleet()).status_code == 404
        monkeypatch.setattr(settings, "claude_relay_secret", SECRET)
        assert _signed(client, "/claude/fleet", _fleet(), secret="wrong").status_code == 401
        assert _signed(client, "/claude/fleet", _fleet(sent_at="2020-01-01T00:00:00Z")).status_code == 401

    def test_push_then_admin_reads_mode_and_seats(self, client, auth, relay_on, leader):
        r = _signed(client, "/claude/fleet", _fleet())
        assert r.status_code == 200 and r.json()["seats"] == 3 and r.json()["unregistered"] == 2
        body = client.get("/claude/fleet", headers=auth(leader)).json()
        assert body["stale"] is False
        latest = body["latest"]
        assert latest["mode"]["mode"] == "default" and latest["mode"]["why"] == "room is normal"
        assert latest["unregistered"] == 2
        names = [s["name"] for s in latest["seats"]]
        assert names == ["a", "d", "video-decider"]
        a = latest["seats"][0]
        assert a["role"] == "worker-be" and a["account"] == "a3" and a["reach"]["logs"] == "supervisor.log"
        assert a["progress_at"] == "2026-12-12T09:00:00Z"
        assert len(body["history"]) == 1 and body["history"][0]["running"] == 2

    def test_members_and_bots_cannot_read(self, client, auth, relay_on, alice, admin_h, agent_a):
        _signed(client, "/claude/fleet", _fleet())
        assert client.get("/claude/fleet", headers=auth(alice)).status_code == 403
        assert client.get("/claude/fleet", headers=agent_a).status_code == 403

    def test_nothing_pushed_yet(self, client, auth, leader):
        body = client.get("/claude/fleet", headers=auth(leader)).json()
        assert body["latest"] is None and body["stale"] is True and body["history"] == []

    def test_bad_payloads(self, client, relay_on):
        assert _signed(client, "/claude/fleet", _fleet(seats="no")).status_code == 422
        assert _signed(client, "/claude/fleet", _fleet(unregistered="x")).status_code == 422
        too_many = [{"name": f"s{i}"} for i in range(301)]
        assert _signed(client, "/claude/fleet", _fleet(seats=too_many)).status_code == 422
        # Rows without a name are dropped, long text is cut.
        r = _signed(client, "/claude/fleet", _fleet(seats=[{"role": "x"}, {"name": "n" * 200, "task": "t" * 900}]))
        assert r.status_code == 200 and r.json()["seats"] == 1

    def test_keeps_a_day_and_marks_old_pushes_stale(self, client, auth, relay_on, leader, db_session):
        _signed(client, "/claude/fleet", _fleet())
        row = db_session.query(ClaudeFleetSnapshot).one()
        row.received_at = utcnow() - timedelta(hours=settings.claude_fleet_keep_hours + 1)
        db_session.commit()
        assert client.get("/claude/fleet", headers=auth(leader)).json()["stale"] is True
        _signed(client, "/claude/fleet", _fleet(mode={"mode": "max", "forced_until": "2026-12-13T08:00:00Z"}))
        assert db_session.query(ClaudeFleetSnapshot).count() == 1
        body = client.get("/claude/fleet?history_hours=0", headers=auth(leader)).json()
        assert body["latest"]["mode"]["mode"] == "max"
        assert body["latest"]["mode"]["forced_until"] == "2026-12-13T08:00:00Z"
        assert body["history"] == []


class TestSeatLabel:
    def test_admin_sees_role_and_mode_on_a_task_the_agent_claimed(self, client, auth, relay_on, admin_h, alice,
                                                                   agent_a):
        tid = _import(client, admin_h, "S-1")
        assert client.post(f"/tasks/{tid}/claim", headers=agent_a, json={}).status_code == 200
        # No push yet: no label.
        assert client.get(f"/tasks/{tid}", headers=admin_h).json()["seat"] is None
        _signed(client, "/claude/fleet", _fleet())
        seat = client.get(f"/tasks/{tid}", headers=admin_h).json()["seat"]
        assert seat["seat"] == "a" and seat["role"] == "worker-be" and seat["mode"] == "default"
        assert seat["stale"] is False
        row = next(t for t in client.get("/tasks", headers=admin_h).json() if t["id"] == tid)
        assert row["seat"]["role"] == "worker-be"
        # Members do not get it.
        assert client.get(f"/tasks/{tid}", headers=auth(alice)).json()["seat"] is None

    def test_label_follows_the_newest_push(self, client, relay_on, admin_h, agent_a):
        tid = _import(client, admin_h, "S-2")
        client.post(f"/tasks/{tid}/claim", headers=agent_a, json={})
        _signed(client, "/claude/fleet", _fleet())
        seats = _fleet()["seats"]
        seats[0]["mode"] = "light(park)"
        _signed(client, "/claude/fleet", _fleet(seats=seats))
        assert client.get(f"/tasks/{tid}", headers=admin_h).json()["seat"]["mode"] == "light(park)"

    def test_no_label_without_a_live_claim_or_a_seat(self, client, relay_on, admin_h, agent_b):
        _signed(client, "/claude/fleet", _fleet())
        tid = _import(client, admin_h, "S-3")
        assert client.get(f"/tasks/{tid}", headers=admin_h).json()["seat"] is None
        client.post(f"/tasks/{tid}/claim", headers=agent_b, json={})
        assert client.get(f"/tasks/{tid}", headers=admin_h).json()["seat"] is None


# --- G4: stale claims ------------------------------------------------------------


class TestStaleClaims:
    def test_claimed_and_idle_hours(self, client, admin_h, agent_a, agent_b, db_session):
        fresh = _import(client, admin_h, "C-1")
        idle = _import(client, admin_h, "C-2")
        free = _import(client, admin_h, "C-3")
        client.post(f"/tasks/{fresh}/claim", headers=agent_a, json={})
        client.post(f"/tasks/{idle}/claim", headers=agent_b, json={})
        task = db_session.get(Task, idle)
        task.claim_expires_at = utcnow() + timedelta(hours=settings.claim_idle_free_hours - 30)
        db_session.commit()

        ids = {t["id"] for t in client.get("/tasks?claimed=1", headers=admin_h).json()}
        assert ids == {fresh, idle} and free not in ids
        ids = {t["id"] for t in client.get("/tasks?claimed=1&idle_hours=24", headers=admin_h).json()}
        assert ids == {idle}
        row = next(t for t in client.get("/tasks?idle_hours=24", headers=admin_h).json())
        assert row["claim_idle_since"] is not None
        assert client.get("/tasks?claimed=1&idle_hours=40", headers=admin_h).json() == []
        facets = client.get("/tasks/facets?claimed=1&idle_hours=24", headers=admin_h).json()
        assert facets["total"] == 1

    def test_expired_claims_are_not_listed(self, client, admin_h, agent_a, db_session):
        tid = _import(client, admin_h, "C-4")
        client.post(f"/tasks/{tid}/claim", headers=agent_a, json={})
        db_session.get(Task, tid).claim_expires_at = utcnow() - timedelta(minutes=1)
        db_session.commit()
        assert client.get("/tasks?claimed=1&idle_hours=0", headers=admin_h).json() == []
        assert client.get("/tasks?idle_hours=-1", headers=admin_h).status_code == 422


# --- G9: dry run -------------------------------------------------------------------


class TestDryRun:
    def test_status_change_answers_and_writes_nothing(self, client, admin_h, db_session):
        tid = _import(client, admin_h, "D-1")
        before = _counts(db_session)
        r = client.patch(f"/tasks/{tid}/status", headers={**admin_h, **DRY}, json={"status": "blocked"})
        assert r.status_code == 200, r.text
        assert r.headers["X-Dry-Run"] == "1"
        body = r.json()
        assert body["dry_run"] is True and body["task"]["status"] == "blocked"
        assert [e["event"] for e in body["would"]["events"]] == ["status_changed"]
        # The task shown is the one after the move, its new event included.
        assert body["task"]["events"][-1]["event_type"] == "status_changed"
        db_session.expire_all()
        task = db_session.get(Task, tid)
        assert task.status.value == "to_do" and task.version == 1
        assert _counts(db_session) == before

    def test_refusals_are_the_real_ones(self, client, admin_h, agent_a, db_session):
        tid = _import(client, admin_h, "D-2")
        r = client.patch(f"/tasks/{tid}/status", headers={**agent_a, **DRY}, json={"status": "done"})
        assert r.status_code == 409
        r = client.patch(f"/tasks/{tid}/status", headers={**admin_h, **DRY},
                         json={"status": "blocked", "expected_version": 9})
        assert r.status_code == 409 and "version" in r.json()["detail"]

    def test_patch_task_writes_nothing(self, client, admin_h, db_session):
        tid = _import(client, admin_h, "D-3")
        r = client.patch(f"/tasks/{tid}", headers={**admin_h, **DRY}, json={"title": "New title", "tags": ["x"]})
        assert r.status_code == 200 and r.json()["task"]["title"] == "New title"
        assert r.json()["would"]["events"][0]["event"] == "field_changed"
        db_session.expire_all()
        assert db_session.get(Task, tid).title == "Task D-3"

    def test_approve_and_send_back(self, client, admin_h, lead_bot, in_review, db_session):
        before = _counts(db_session)
        r = client.post(f"/tasks/{in_review}/approve", headers={**lead_bot, **DRY}, json={"note": NOTE})
        assert r.status_code == 200, r.text
        would = r.json()["would"]
        assert [e["event"] for e in would["events"]][:2] == ["approved", "closed"]
        assert r.json()["task"]["status"] == "done"
        r = client.post(f"/tasks/{in_review}/send-back", headers={**lead_bot, **DRY}, json={"note": SENDBACK})
        assert r.status_code == 200, r.text
        assert r.json()["task"]["status"] == "to_do" and "cs-queue-a" in r.json()["task"]["tags"]
        assert r.json()["would"]["notifications"].get("rejected", 0) >= 1
        db_session.expire_all()
        task = db_session.get(Task, in_review)
        assert task.status.value == "in_review"
        assert _counts(db_session) == before
        # The bot's limits hold in a dry run too.
        r = client.patch(f"/tasks/{in_review}/status", headers={**lead_bot, **DRY}, json={"status": "dropped",
                                                                                          "comment": "x"})
        assert r.status_code == 403

    def test_header_off_values_do_a_real_write(self, client, admin_h, db_session):
        tid = _import(client, admin_h, "D-4")
        r = client.patch(f"/tasks/{tid}/status", headers={**admin_h, "X-Dry-Run": "0"}, json={"status": "blocked"})
        assert r.status_code == 200 and r.json()["status"] == "blocked"


# --- G11: status batch ---------------------------------------------------------------


class TestStatusBatch:
    def test_each_task_its_own_result(self, client, admin_h, db_session):
        a = _import(client, admin_h, "B-1")
        b = _import(client, admin_h, "B-2")
        c = _import(client, admin_h, "B-3")
        r = client.post("/tasks/status-batch", headers=admin_h, json={"items": [
            {"task_id": a, "status": "blocked", "expected_version": 1},
            {"task_id": b, "status": "blocked", "expected_version": 7},
            {"task_id": c, "status": "dropped"},
            {"task_id": 99999, "status": "blocked"},
        ]})
        assert r.status_code == 200, r.text
        res = {x["task_id"]: x for x in r.json()}
        assert res[a]["result"] == "moved" and res[a]["from_status"] == "to_do" and res[a]["status"] == "blocked"
        assert res[a]["version"] == 2
        assert res[b]["result"] == "error" and res[b]["code"] == 409
        assert res[c]["result"] == "error" and res[c]["code"] == 422 and "reason" in res[c]["error"]
        assert res[99999]["code"] == 404
        db_session.expire_all()
        assert db_session.get(Task, a).status.value == "blocked"
        assert db_session.get(Task, b).status.value == "to_do"
        assert db_session.get(Task, c).status.value == "to_do"

    def test_limits(self, client, admin_h, monkeypatch):
        a = _import(client, admin_h, "B-4")
        r = client.post("/tasks/status-batch", headers=admin_h, json={"items": [
            {"task_id": a, "status": "blocked"}, {"task_id": a, "status": "to_do"}]})
        assert r.status_code == 422 and f"#{a}" in r.json()["detail"]
        monkeypatch.setattr(settings, "status_batch_max", 1)
        b = _import(client, admin_h, "B-5")
        r = client.post("/tasks/status-batch", headers=admin_h, json={"items": [
            {"task_id": a, "status": "blocked"}, {"task_id": b, "status": "blocked"}]})
        assert r.status_code == 422
        assert client.post("/tasks/status-batch", headers=admin_h, json={"items": []}).status_code == 422

    def test_review_bot_limits_apply(self, client, admin_h, agent_a, lead_bot, in_review, db_session):
        other = _import(client, admin_h, "B-6")
        r = client.post("/tasks/status-batch", headers=lead_bot, json={"items": [
            {"task_id": in_review, "status": "done", "comment": NOTE},
            {"task_id": other, "status": "dropped", "comment": "no"},
        ]})
        assert r.status_code == 200, r.text
        res = {x["task_id"]: x for x in r.json()}
        assert res[in_review]["result"] == "moved" and res[in_review]["status"] == "done"
        assert res[other]["result"] == "error" and res[other]["code"] == 403
        db_session.expire_all()
        assert db_session.get(Task, other).status.value == "to_do"

    def test_worker_cannot_close_through_the_batch(self, client, admin_h, agent_a, in_review):
        r = client.post("/tasks/status-batch", headers=agent_a, json={"items": [
            {"task_id": in_review, "status": "done"}]})
        assert r.status_code == 200 and r.json()[0]["code"] == 409

    def test_dry_run_writes_nothing(self, client, admin_h, db_session):
        a = _import(client, admin_h, "B-7")
        before = _counts(db_session)
        r = client.post("/tasks/status-batch", headers={**admin_h, **DRY}, json={"items": [
            {"task_id": a, "status": "blocked"}]})
        assert r.status_code == 200 and r.headers["X-Dry-Run"] == "1"
        assert r.json()[0]["result"] == "moved" and r.json()[0]["status"] == "blocked"
        db_session.expire_all()
        assert db_session.get(Task, a).status.value == "to_do"
        assert _counts(db_session) == before

    @pytest.mark.parametrize("target", ["blocked", "in_progress"])
    def test_same_answer_as_the_single_route(self, client, admin_h, alice, auth, target):
        a = _import(client, admin_h, f"B-8-{target}")
        b = _import(client, admin_h, f"B-9-{target}")
        h = auth(alice)
        single = client.patch(f"/tasks/{a}/status", headers=h, json={"status": target})
        batch = client.post("/tasks/status-batch", headers=h, json={"items": [{"task_id": b, "status": target}]})
        assert batch.status_code == 200
        assert batch.json()[0]["code"] == single.status_code
