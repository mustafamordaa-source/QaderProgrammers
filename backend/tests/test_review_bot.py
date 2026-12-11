"""The review bot (`can_review`): approve, send back, queue tags, the review
queue and a lead's reopen. Tests P1 to P10 are the permission checks the
review bot must pass before it runs unattended."""

from __future__ import annotations

from datetime import timedelta

import pytest

from app.events import log_event
from app.models import EventType, Notification, Side, Task, TaskStatus, utcnow

HANDBACK = "Summary: login works\nChecks run: pytest, 12 passed\nLeft: nothing\n"
NOTE = "Closed by the lead check.\nPRs: #41 (merged).\nChecks: every PR merged, criteria 1 of 1 met."
SENDBACK = "Sent back by the lead check.\n\n**What failed:** the changelog entry is missing."


def _bot(client, admin_h, handle, *, can_work=False, can_review=False):
    body = {"name": handle, "email": f"{handle}@bots.example.com", "account_type": "bot",
            "handle": handle, "sides": ["fe", "be", "content"], "can_work": can_work, "can_review": can_review}
    r = client.post("/users", headers=admin_h, json=body)
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _token(client, admin_h, bot_id, agent, **extra):
    r = client.post(f"/users/{bot_id}/tokens", headers=admin_h,
                    json={"name": agent, "expires_days": 30, "agent_name": agent, **extra})
    assert r.status_code == 201, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


@pytest.fixture()
def admin_h(auth, leader):
    return auth(leader)


@pytest.fixture()
def worker_id(client, admin_h):
    return _bot(client, admin_h, "qader-claude", can_work=True)


@pytest.fixture()
def agent_a(client, admin_h, worker_id):
    return _token(client, admin_h, worker_id, "cs-agent-a")


@pytest.fixture()
def agent_b(client, admin_h, worker_id):
    return _token(client, admin_h, worker_id, "cs-agent-b")


@pytest.fixture()
def reviewer_id(client, admin_h):
    return _bot(client, admin_h, "qader-lead", can_review=True)


@pytest.fixture()
def lead_bot(client, admin_h, reviewer_id):
    return _token(client, admin_h, reviewer_id, "cs-lead", review_sides=["be", "fe"])


def _import(client, admin_h, key, **fields):
    item = {"external_key": key, "title": f"Task {key}", "side": "be", "status": "to_do",
            "criteria": ["It works"], **fields}
    r = client.post("/tasks/import", headers=admin_h, json={"tasks": [item]})
    assert r.status_code == 200, r.text
    return r.json()[0]["id"]


def _work(client, tid, h, *, handback=True):
    """Claim, meet the criterion, hand back and move to review, as `h`."""
    r = client.post(f"/tasks/{tid}/claim", headers=h, json={})
    assert r.status_code == 200, r.text
    r = client.patch(f"/tasks/{tid}/criteria/1", headers=h, json={"state": "met", "evidence": "pytest passes"})
    assert r.status_code == 200, r.text
    if handback:
        r = client.post(f"/tasks/{tid}/comments", headers=h, json={"kind": "handback", "body": HANDBACK})
        assert r.status_code == 201, r.text
    r = client.patch(f"/tasks/{tid}/status", headers=h, json={"status": "in_review"})
    assert r.status_code == 200, r.text
    return r.json()


@pytest.fixture()
def in_review(client, admin_h, agent_a):
    """A backend task agent A worked and handed back."""
    tid = _import(client, admin_h, "R-1", tags=["cs-queue-a", "api"])
    _work(client, tid, agent_a)
    return tid


class TestSwitchAndTokens:
    def test_only_bots_and_never_with_can_work(self, client, admin_h, alice, worker_id):
        r = client.patch(f"/users/{alice.id}", headers=admin_h, json={"can_review": True})
        assert r.status_code == 422
        r = client.patch(f"/users/{worker_id}", headers=admin_h, json={"can_review": True})
        assert r.status_code == 422 and "not both" in r.json()["detail"]
        r = client.post("/users", headers=admin_h, json={
            "name": "x", "email": "x@bots.example.com", "account_type": "bot", "can_work": True, "can_review": True})
        assert r.status_code == 422

    def test_review_token_needs_agent_and_sides_and_holds_only_review_scopes(self, client, admin_h, reviewer_id):
        r = client.post(f"/users/{reviewer_id}/tokens", headers=admin_h, json={"name": "t", "review_sides": ["be"]})
        assert r.status_code == 422 and "agent_name" in r.json()["detail"]
        r = client.post(f"/users/{reviewer_id}/tokens", headers=admin_h, json={"name": "t", "agent_name": "cs-lead"})
        assert r.status_code == 422 and "review_sides" in r.json()["detail"]
        r = client.post(f"/users/{reviewer_id}/tokens", headers=admin_h,
                        json={"name": "t", "agent_name": "cs-lead", "review_sides": ["be"],
                              "scopes": ["tasks:read", "tasks:review", "claims"]})
        assert r.status_code == 422
        r = client.post(f"/users/{reviewer_id}/tokens", headers=admin_h,
                        json={"name": "t", "agent_name": "cs-lead", "review_sides": ["fe", "be"]})
        assert r.status_code == 201, r.text
        assert set(r.json()["scopes"]) == {"tasks:read", "tasks:review", "comments:write"}
        assert r.json()["review_sides"] == ["be", "fe"]

    def test_nobody_else_gets_the_review_scope(self, client, admin_h, auth, alice, worker_id):
        r = client.post(f"/users/{worker_id}/tokens", headers=admin_h,
                        json={"name": "t", "scopes": ["tasks:read", "tasks:review"]})
        assert r.status_code == 422
        r = client.post(f"/users/{worker_id}/tokens", headers=admin_h,
                        json={"name": "t", "agent_name": "cs-agent-z", "review_sides": ["be"]})
        assert r.status_code == 422
        r = client.post("/auth/tokens", headers=auth(alice), json={"name": "t", "scopes": ["tasks:review"]})
        assert r.status_code == 422
        assert "tasks:review" not in client.get("/auth/scopes", headers=auth(alice)).json()

    def test_editing_the_bot_keeps_its_review_tokens(self, client, admin_h, reviewer_id, lead_bot):
        # The Users page sends can_work: false on every save of a bot.
        r = client.patch(f"/users/{reviewer_id}", headers=admin_h, json={"name": "Lead bot", "can_work": False})
        assert r.status_code == 200 and r.json()["can_review"] is True
        who = client.get("/auth/whoami", headers=lead_bot).json()
        assert who["can_review"] is True and "tasks:review" in who["scopes"]
        assert who["agent"] == "cs-lead" and who["token"]["review_sides"] == ["be", "fe"]

    def test_switching_review_off_trims_and_revokes(self, client, admin_h, reviewer_id, lead_bot):
        r = client.patch(f"/users/{reviewer_id}", headers=admin_h, json={"can_review": False})
        assert r.status_code == 200
        tokens = client.get(f"/users/{reviewer_id}/tokens", headers=admin_h).json()
        assert "tasks:review" not in tokens[0]["scopes"]


class TestPermissions:
    """P1 to P10: what the review bot's token may and may not do."""

    def test_p1_a_bot_cannot_lead_and_done_is_terminal(self, client, admin_h, reviewer_id, lead_bot, in_review):
        r = client.patch(f"/users/{reviewer_id}", headers=admin_h, json={"roles": ["lead"]})
        assert r.status_code == 422
        r = client.post(f"/tasks/{in_review}/approve", headers=lead_bot, json={"note": NOTE})
        assert r.status_code == 200, r.text
        r = client.patch(f"/tasks/{in_review}/status", headers=lead_bot, json={"status": "in_progress", "comment": "x"})
        assert r.status_code == 409
        r = client.patch(f"/tasks/{in_review}/status", headers=admin_h, json={"status": "in_review"})
        assert r.status_code == 409

    def test_p2_closes_an_agent_task(self, client, lead_bot, in_review, worker_id, db_session):
        r = client.post(f"/tasks/{in_review}/approve", headers=lead_bot, json={"note": NOTE})
        assert r.status_code == 200, r.text
        out = r.json()
        assert out["status"] == "done"
        assert out["tags"] == ["api"]  # queue tags go on close
        events = [(e["event_type"], e["agent_name"]) for e in out["events"]]
        assert ("approved", "cs-lead") in events and ("closed", "cs-lead") in events
        approved = next(e for e in out["events"] if e["event_type"] == "approved")
        assert approved["comment"] == NOTE
        told = db_session.query(Notification).filter_by(user_id=worker_id, kind="approved").all()
        assert [n.for_agent for n in told] == ["cs-agent-a"]

    def test_p2_also_through_the_status_route(self, client, lead_bot, in_review):
        r = client.patch(f"/tasks/{in_review}/status", headers=lead_bot, json={"status": "done", "comment": NOTE})
        assert r.status_code == 200 and r.json()["status"] == "done"

    def test_p3_a_person_wrote_the_last_handback(self, client, admin_h, auth, alice, lead_bot):
        tid = _import(client, admin_h, "R-3")
        _work(client, tid, auth(alice))
        for call in (lambda: client.post(f"/tasks/{tid}/approve", headers=lead_bot, json={"note": NOTE}),
                     lambda: client.post(f"/tasks/{tid}/send-back", headers=lead_bot, json={"note": SENDBACK})):
            r = call()
            assert r.status_code == 403 and "person" in r.json()["detail"]

    def test_p3_a_person_assigned_next_to_the_bot(self, client, admin_h, alice, worker_id, agent_a, lead_bot):
        tid = _import(client, admin_h, "R-3b")
        r = client.patch(f"/tasks/{tid}/assign", headers=admin_h,
                         json={"assignee_1_id": alice.id, "assignee_2_id": worker_id})
        assert r.status_code == 200, r.text
        _work(client, tid, agent_a)
        r = client.post(f"/tasks/{tid}/approve", headers=lead_bot, json={"note": NOTE})
        assert r.status_code == 403 and "person owns" in r.json()["detail"]

    def test_p4_its_own_agent_name_wrote_the_last_handback(self, client, admin_h, worker_id, lead_bot):
        same_name = _token(client, admin_h, worker_id, "cs-lead")
        tid = _import(client, admin_h, "R-4")
        _work(client, tid, same_name)
        r = client.post(f"/tasks/{tid}/approve", headers=lead_bot, json={"note": NOTE})
        assert r.status_code == 403 and "cs-lead" in r.json()["detail"]

    def test_p5_no_drop_triage_import_restricted_assign_criteria_claim(
            self, client, admin_h, lead_bot, in_review, worker_id):
        r = client.patch(f"/tasks/{in_review}/status", headers=lead_bot, json={"status": "dropped", "comment": "x"})
        assert r.status_code == 403
        r = client.post("/tasks/triage", headers=lead_bot, json={"task_ids": [in_review], "to": "to_do"})
        assert r.status_code == 403
        r = client.post("/tasks/import", headers=lead_bot, json={"tasks": [{"external_key": "X", "title": "x"}]})
        assert r.status_code == 403
        for body in ({"restricted": True}, {"assign_only": True}, {"title": "new"}, {"description": "new"}):
            r = client.patch(f"/tasks/{in_review}", headers=lead_bot, json=body)
            assert r.status_code == 403, body
        r = client.patch(f"/tasks/{in_review}/assign", headers=lead_bot, json={"assignee_1_id": worker_id})
        assert r.status_code == 403
        r = client.patch(f"/tasks/{in_review}/criteria/1", headers=lead_bot, json={"state": "open"})
        assert r.status_code == 403
        r = client.post(f"/tasks/{in_review}/reject", headers=lead_bot, json={"comment": "x"})
        assert r.status_code == 403
        other = _import(client, admin_h, "R-5")
        r = client.post(f"/tasks/{other}/claim", headers=lead_bot, json={})
        assert r.status_code == 403
        r = client.post("/tasks", headers=lead_bot, json={"title": "idea"})
        assert r.status_code == 403
        r = client.post(f"/tasks/{in_review}/reopen", headers=lead_bot, json={})
        assert r.status_code == 403

    def test_p6_restricted_tasks_stay_hidden(self, client, admin_h, lead_bot, agent_a, worker_id):
        tid = _import(client, admin_h, "R-6", restricted=True)
        r = client.patch(f"/tasks/{tid}/assign", headers=admin_h, json={"assignee_1_id": worker_id})
        assert r.status_code == 200
        _work(client, tid, agent_a)
        assert client.get(f"/tasks/{tid}", headers=lead_bot).status_code == 404
        r = client.post(f"/tasks/{tid}/approve", headers=lead_bot, json={"note": NOTE})
        assert r.status_code == 404
        ids = [row["id"] for row in client.get("/tasks/review-queue", headers=lead_bot).json()]
        assert tid not in ids

    def test_p7_adds_and_removes_a_queue_tag(self, client, admin_h, lead_bot):
        tid = _import(client, admin_h, "R-7", tags=["api"])
        r = client.patch(f"/tasks/{tid}", headers=lead_bot, json={"tags": ["api", "cs-queue-a"]})
        assert r.status_code == 200 and r.json()["tags"] == ["api", "cs-queue-a"]
        version = r.json()["version"]
        r = client.patch(f"/tasks/{tid}", headers=lead_bot, json={"tags": ["api", "cs-fallback"],
                                                                    "expected_version": version})
        assert r.status_code == 200 and r.json()["tags"] == ["api", "cs-fallback"]
        r = client.patch(f"/tasks/{tid}", headers=lead_bot, json={"tags": ["api"], "expected_version": version})
        assert r.status_code == 409  # stale version

    def test_p8_other_tags_and_guarded_tasks(self, client, admin_h, alice, lead_bot):
        tid = _import(client, admin_h, "R-8", tags=["api"])
        for tags in (["api", "needs-approval"], [], ["cs-queue-a"]):
            r = client.patch(f"/tasks/{tid}", headers=lead_bot, json={"tags": tags})
            assert r.status_code == 403, tags
        lead_assigns = _import(client, admin_h, "R-8b", assign_only=True)
        content = _import(client, admin_h, "R-8c", side="content")
        person = _import(client, admin_h, "R-8d")
        client.patch(f"/tasks/{person}/assign", headers=admin_h, json={"assignee_1_id": alice.id})
        for t in (lead_assigns, content, person):
            r = client.patch(f"/tasks/{t}", headers=lead_bot, json={"tags": ["cs-queue-a"]})
            assert r.status_code == 403, t

    def test_p8_no_tags_on_backlog_or_waiting_work(self, client, admin_h, lead_bot, make_task, db_session):
        backlog = _import(client, admin_h, "R-8e", status="backlog")
        r = client.patch(f"/tasks/{backlog}", headers=lead_bot, json={"tags": ["cs-queue-a"]})
        assert r.status_code == 403 and "backlog" in r.json()["detail"]
        waiting = make_task(status=TaskStatus.needs_confirm)
        waiting.side = Side.be
        db_session.commit()
        r = client.patch(f"/tasks/{waiting.id}", headers=lead_bot, json={"tags": ["cs-queue-a"]})
        assert r.status_code == 403 and "needs_confirm" in r.json()["detail"]

    def test_p3_an_old_bot_handback_does_not_open_a_persons_round(
            self, client, admin_h, auth, alice, lead_bot, in_review):
        # Agent A handed back; a lead sends it back; a person claims, works and moves it to
        # review from the browser with no hand-back. The old bot hand-back must not count.
        r = client.post(f"/tasks/{in_review}/send-back", headers=admin_h, json={"note": SENDBACK})
        assert r.status_code == 200, r.text
        alice_h = auth(alice)
        assert client.post(f"/tasks/{in_review}/claim", headers=alice_h, json={}).status_code == 200
        r = client.patch(f"/tasks/{in_review}/status", headers=alice_h, json={"status": "in_review"})
        assert r.status_code == 200, r.text
        for call in (lambda: client.post(f"/tasks/{in_review}/approve", headers=lead_bot, json={"note": NOTE}),
                     lambda: client.post(f"/tasks/{in_review}/send-back", headers=lead_bot, json={"note": SENDBACK}),
                     lambda: client.patch(f"/tasks/{in_review}/status", headers=lead_bot,
                                          json={"status": "done", "comment": NOTE})):
            r = call()
            assert r.status_code == 403 and "moved it to review" in r.json()["detail"], r.text
        row = next(t for t in client.get("/tasks/review-queue", headers=lead_bot).json() if t["id"] == in_review)
        assert row["reviewable"] is False

    def test_p3_a_proposing_bots_handback_does_not_count(self, client, admin_h, auth, alice, lead_bot):
        scanner = _bot(client, admin_h, "scanner")
        scan_h = _token(client, admin_h, scanner, "scan-1")
        r = client.post("/tasks", headers=scan_h, json={"title": "Found a bug", "side": "be"})
        assert r.status_code == 201 and r.json()["status"] == "proposed", r.text
        tid = r.json()["id"]
        r = client.post(f"/tasks/{tid}/comments", headers=scan_h, json={"kind": "handback", "body": HANDBACK})
        assert r.status_code == 201, r.text
        r = client.post("/tasks/triage", headers=admin_h, json={"task_ids": [tid], "to": "to_do", "side": "be"})
        assert r.status_code == 200, r.text
        alice_h = auth(alice)
        assert client.post(f"/tasks/{tid}/claim", headers=alice_h, json={}).status_code == 200
        assert client.patch(f"/tasks/{tid}/status", headers=alice_h, json={"status": "in_review"}).status_code == 200
        r = client.post(f"/tasks/{tid}/approve", headers=lead_bot, json={"note": NOTE})
        assert r.status_code == 403

    def test_p9_a_side_outside_the_token(self, client, admin_h, agent_a, lead_bot, reviewer_id):
        tid = _import(client, admin_h, "R-9", side="content")
        _work(client, tid, agent_a)
        r = client.post(f"/tasks/{tid}/approve", headers=lead_bot, json={"note": NOTE})
        assert r.status_code == 403 and "sides" in r.json()["detail"]
        fe_only = _token(client, admin_h, reviewer_id, "laptop-lead", review_sides=["fe"])
        be = _import(client, admin_h, "R-9b")
        _work(client, be, agent_a)
        r = client.patch(f"/tasks/{be}/status", headers=fe_only, json={"status": "done", "comment": NOTE})
        assert r.status_code == 403

    def test_p10_a_worker_token_cannot_close(self, client, agent_a, agent_b, in_review):
        r = client.patch(f"/tasks/{in_review}/status", headers=agent_b, json={"status": "done"})
        assert r.status_code == 409
        r = client.post(f"/tasks/{in_review}/approve", headers=agent_b, json={"note": NOTE})
        assert r.status_code == 403


class TestApprove:
    def test_needs_review_status_version_and_met_criteria(self, client, admin_h, agent_a, lead_bot):
        tid = _import(client, admin_h, "A-1")
        r = client.post(f"/tasks/{tid}/approve", headers=lead_bot, json={"note": NOTE})
        assert r.status_code == 403  # no hand-back yet: a lead's call
        task = _work(client, tid, agent_a)
        r = client.post(f"/tasks/{tid}/approve", headers=lead_bot,
                        json={"note": NOTE, "expected_version": task["version"] - 1})
        assert r.status_code == 409
        r = client.post(f"/tasks/{tid}/approve", headers=lead_bot, json={"note": "  "})
        assert r.status_code == 422

    def test_open_criteria_refuse_the_close(self, client, admin_h, lead_bot, in_review):
        r = client.patch(f"/tasks/{in_review}/criteria/1", headers=admin_h, json={"state": "open"})
        assert r.status_code == 200, r.text
        r = client.post(f"/tasks/{in_review}/approve", headers=lead_bot, json={"note": NOTE})
        assert r.status_code == 409 and "criteria still open" in r.json()["detail"]

    def test_a_lead_uses_the_same_verbs_and_a_member_cannot(self, client, auth, admin_h, alice, in_review):
        r = client.post(f"/tasks/{in_review}/approve", headers=auth(alice), json={"note": NOTE})
        assert r.status_code == 403
        r = client.post(f"/tasks/{in_review}/approve", headers=admin_h, json={"note": NOTE})
        assert r.status_code == 200 and r.json()["status"] == "done"

    def test_the_note_passes_the_text_check(self, client, lead_bot, in_review, db_session):
        r = client.post(f"/tasks/{in_review}/approve", headers=lead_bot,
                        json={"note": "Closed. key sk-abcdefghijklmnopqrstuvwxyz0123"})
        assert r.status_code == 422 and "API key" in r.json()["detail"]
        db_session.expire_all()
        assert db_session.get(Task, in_review).status is TaskStatus.in_review


class TestSendBack:
    def test_one_call_returns_routes_and_tells_the_owner(self, client, admin_h, agent_a, agent_b, lead_bot,
                                                        worker_id, db_session):
        tid = _import(client, admin_h, "S-1", tags=["cs-queue-a", "api"])
        _work(client, tid, agent_b)
        r = client.post(f"/tasks/{tid}/send-back", headers=lead_bot, json={"note": SENDBACK})
        assert r.status_code == 200, r.text
        out = r.json()
        assert out["status"] == "to_do" and out["claimed_by"] is None
        assert out["tags"] == ["api", "cs-queue-b"]
        review = [c for c in out["comments"] if c["kind"] == "review"]
        assert len(review) == 1 and review[0]["body"] == SENDBACK and review[0]["agent_name"] == "cs-lead"
        kinds = [e["event_type"] for e in out["events"]]
        assert "rejected" in kinds and kinds[-1] == "field_changed"
        told = db_session.query(Notification).filter_by(user_id=worker_id, kind="rejected").all()
        assert [n.for_agent for n in told] == ["cs-agent-b"]
        # The owner claims it again, fixes it and hands it back; another round works.
        listed = client.get("/tasks?tag=cs-queue-b&claimable=true", headers=agent_b).json()
        assert [t["id"] for t in listed] == [tid]
        _work(client, tid, agent_b)
        r = client.post(f"/tasks/{tid}/approve", headers=lead_bot, json={"note": NOTE})
        assert r.status_code == 200 and r.json()["tags"] == ["api"]

    def test_backlog_work_goes_back_to_the_backlog(self, client, admin_h, agent_a, lead_bot):
        tid = _import(client, admin_h, "S-2", status="backlog")
        _work(client, tid, agent_a)
        r = client.post(f"/tasks/{tid}/send-back", headers=lead_bot, json={"note": SENDBACK})
        assert r.status_code == 200 and r.json()["status"] == "backlog"

    def test_route_tag_override_and_check(self, client, lead_bot, in_review):
        r = client.post(f"/tasks/{in_review}/send-back", headers=lead_bot,
                        json={"note": SENDBACK, "route_tag": "needs-approval"})
        assert r.status_code == 422
        r = client.post(f"/tasks/{in_review}/send-back", headers=lead_bot,
                        json={"note": SENDBACK, "route_tag": "cs-queue-h"})
        assert r.status_code == 200 and r.json()["tags"] == ["api", "cs-queue-h"]

    def test_an_agent_name_without_a_queue_leaves_no_tag(self, client, admin_h, worker_id, lead_bot):
        plain_name = _token(client, admin_h, worker_id, "server-scan")
        tid = _import(client, admin_h, "S-4", tags=["cs-queue-a"])
        _work(client, tid, plain_name)
        r = client.post(f"/tasks/{tid}/send-back", headers=lead_bot, json={"note": SENDBACK})
        assert r.status_code == 200 and r.json()["tags"] == []

    def test_comments_only_where_it_reviewed(self, client, admin_h, lead_bot, in_review):
        other = _import(client, admin_h, "S-5")
        r = client.post(f"/tasks/{other}/comments", headers=lead_bot, json={"body": "hello"})
        assert r.status_code == 403
        r = client.post(f"/tasks/{in_review}/comments", headers=lead_bot, json={"body": "hello"})
        assert r.status_code == 403
        client.post(f"/tasks/{in_review}/send-back", headers=lead_bot, json={"note": SENDBACK})
        r = client.post(f"/tasks/{in_review}/comments", headers=lead_bot, json={"body": "One more detail."})
        assert r.status_code == 201
        r = client.post(f"/tasks/{in_review}/comments", headers=lead_bot,
                        json={"kind": "question", "to": "lead", "body": "?"})
        assert r.status_code == 403


class TestReviewQueue:
    def test_lists_what_a_close_needs(self, client, admin_h, lead_bot, in_review):
        r = client.post(f"/tasks/{in_review}/git", headers=admin_h,
                        json={"repo": "org/app", "kind": "pr", "ref": "41", "state": "merged"})
        assert r.status_code == 201, r.text
        todo = _import(client, admin_h, "Q-2")
        rows = client.get("/tasks/review-queue", headers=lead_bot).json()
        assert [row["id"] for row in rows] == [in_review]
        row = rows[0]
        assert row["last_handback"]["agent_name"] == "cs-agent-a" and row["last_handback"]["is_bot"] is True
        assert row["prs"][0]["ref"] == "41" and row["prs"][0]["state"] == "merged"
        assert (row["criteria_total"], row["criteria_met"], row["criteria_open"]) == (1, 1, 0)
        assert row["open_questions"] == 0 and row["hours_in_review"] is not None
        assert row["reviewable"] is True and row["review_block"] is None
        assert todo not in [r["id"] for r in rows]

    def test_flags_what_the_bot_may_not_touch_and_filters(self, client, admin_h, auth, alice, agent_a, lead_bot,
                                                          in_review):
        person = _import(client, admin_h, "Q-3", side="fe")
        _work(client, person, auth(alice))
        rows = {r["id"]: r for r in client.get("/tasks/review-queue", headers=lead_bot).json()}
        assert rows[person]["reviewable"] is False and "person" in rows[person]["review_block"]
        only = client.get("/tasks/review-queue?reviewable=true", headers=lead_bot).json()
        assert [r["id"] for r in only] == [in_review]
        fe = client.get("/tasks/review-queue?side=fe", headers=lead_bot).json()
        assert [r["id"] for r in fe] == [person]
        assert client.get("/tasks/review-queue?side=nope", headers=lead_bot).status_code == 422
        # A lead sees the same list and may act on every row.
        assert all(r["reviewable"] for r in client.get("/tasks/review-queue", headers=admin_h).json())


class TestReopen:
    def test_a_lead_reopens_a_done_task(self, client, admin_h, lead_bot, in_review, db_session):
        client.post(f"/tasks/{in_review}/approve", headers=lead_bot, json={"note": NOTE})
        r = client.post(f"/tasks/{in_review}/reopen", headers=admin_h, json={"reason": "PR 41 was reverted"})
        assert r.status_code == 200, r.text
        out = r.json()
        assert out["status"] == "in_review"
        last = out["events"][-1]
        assert (last["event_type"], last["from_status"], last["to_status"]) == ("reopened", "done", "in_review")
        assert last["comment"] == "PR 41 was reverted"
        # Back in review, but a lead reopened it: the bot leaves it to a lead.
        r = client.post(f"/tasks/{in_review}/approve", headers=lead_bot, json={"note": NOTE})
        assert r.status_code == 403 and "reopened" in r.json()["detail"]
        r = client.post(f"/tasks/{in_review}/approve", headers=admin_h, json={"note": NOTE})
        assert r.status_code == 200

    def test_reopening_a_subtask_opens_its_part_on_the_parent(self, client, admin_h, agent_a, lead_bot):
        parent = _import(client, admin_h, "O-1", criteria=["Backend half", "Frontend half"])
        r = client.post(f"/tasks/{parent}/criteria/1/take", headers=agent_a, json={})
        assert r.status_code == 201, r.text
        sub = r.json()["id"]
        r = client.patch(f"/tasks/{sub}/criteria/1", headers=agent_a, json={"state": "met", "evidence": "pytest passes"})
        assert r.status_code == 200, r.text
        client.post(f"/tasks/{sub}/comments", headers=agent_a, json={"kind": "handback", "body": HANDBACK})
        r = client.patch(f"/tasks/{sub}/status", headers=agent_a, json={"status": "in_review"})
        assert r.status_code == 200, r.text
        assert client.post(f"/tasks/{sub}/approve", headers=lead_bot, json={"note": NOTE}).status_code == 200
        part = client.get(f"/tasks/{parent}", headers=admin_h).json()["criteria"][0]
        assert part["state"] == "met"
        r = client.post(f"/tasks/{sub}/reopen", headers=admin_h, json={"reason": "wrong close"})
        assert r.status_code == 200, r.text
        out = client.get(f"/tasks/{parent}", headers=admin_h).json()
        assert out["criteria"][0]["state"] == "open" and out["criteria"][0]["evidence"] is None
        last = out["events"][-1]
        assert last["event_type"] == "criterion_changed" and last["data"]["state"] == ["met", "open"]
        assert last["data"]["via"] == sub

    def test_members_and_bots_cannot(self, client, auth, alice, agent_a, lead_bot, in_review, admin_h):
        client.post(f"/tasks/{in_review}/approve", headers=admin_h, json={"note": NOTE})
        for h in (auth(alice), agent_a, lead_bot):
            assert client.post(f"/tasks/{in_review}/reopen", headers=h, json={}).status_code == 403

    def test_only_done_and_only_within_seven_days(self, client, admin_h, make_task, leader, db_session):
        dropped = make_task(status=TaskStatus.dropped)
        assert client.post(f"/tasks/{dropped.id}/reopen", headers=admin_h, json={}).status_code == 409
        open_task = make_task(status=TaskStatus.in_review)
        assert client.post(f"/tasks/{open_task.id}/reopen", headers=admin_h, json={}).status_code == 409
        old = make_task(status=TaskStatus.done)
        log_event(db_session, task_id=old.id, actor_id=leader.id, event_type=EventType.closed,
                  from_status=TaskStatus.in_review, to_status=TaskStatus.done,
                  timestamp=utcnow() - timedelta(days=8))
        db_session.commit()
        r = client.post(f"/tasks/{old.id}/reopen", headers=admin_h, json={})
        assert r.status_code == 409 and "7 days" in r.json()["detail"]
        recent = make_task(status=TaskStatus.done)
        log_event(db_session, task_id=recent.id, actor_id=leader.id, event_type=EventType.closed,
                  from_status=TaskStatus.in_review, to_status=TaskStatus.done,
                  timestamp=utcnow() - timedelta(days=6))
        db_session.commit()
        assert client.post(f"/tasks/{recent.id}/reopen", headers=admin_h, json={}).status_code == 200

    def test_not_under_a_closed_parent(self, client, admin_h, make_task, leader, db_session):
        parent = make_task(status=TaskStatus.done)
        child = make_task(status=TaskStatus.done)
        child.parent_id = parent.id
        log_event(db_session, task_id=child.id, actor_id=leader.id, event_type=EventType.closed,
                  from_status=TaskStatus.in_review, to_status=TaskStatus.done)
        db_session.commit()
        r = client.post(f"/tasks/{child.id}/reopen", headers=admin_h, json={})
        assert r.status_code == 409 and "parent" in r.json()["detail"]
