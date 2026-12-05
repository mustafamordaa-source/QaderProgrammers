"""The feedback board: hidden until an admin shows it, posts, votes, comments,
statuses, duplicates, make-a-task, token scopes and notifications."""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy.orm import sessionmaker

from app import mailer
from app.config import settings
from app.models import Feedback, FeedbackSettings, Notification, Role, Task, utcnow
from tests.conftest import make_user

FEATURE = "Goal: export the list\n\nScope:\n- a CSV button\n"


@pytest.fixture()
def shown(db_session):
    """The board as the team sees it once an admin has shown it."""
    db_session.add(FeedbackSettings(id=1, team_visible=True))
    db_session.commit()


@pytest.fixture()
def handles(db_session, leader, alice, bob, carol):
    leader.handle, alice.handle, bob.handle, carol.handle = "lead", "alice", "bob", "carol"
    db_session.commit()


@pytest.fixture()
def lead_only(db_session):
    """A lead who is not an admin."""
    user = make_user(db_session, "Lina", "lina@example.com", Role.programmer)
    user.set_roles(["lead"])
    user.handle = "lina"
    db_session.commit()
    return user


@pytest.fixture()
def viewer(db_session):
    return make_user(db_session, "Vera", "vera@example.com", Role.viewer)


@pytest.fixture()
def token(client, auth):
    def _token(user, *, scopes=None, agent="laptop-claude"):
        body = {"name": "agent", "expires_days": 7}
        if scopes is not None:
            body["scopes"] = scopes
        r = client.post("/auth/tokens", headers=auth(user), json=body)
        assert r.status_code == 201, r.text
        headers = {"Authorization": f"Bearer {r.json()['token']}"}
        if agent:
            headers["X-Agent"] = agent
        return headers

    return _token


def _post(client, headers, title="Export the list as CSV", **fields):
    r = client.post("/feedback", headers=headers, json={"title": title, **fields})
    assert r.status_code == 201, r.text
    return r.json()


def _rows(db_session, user):
    db_session.expire_all()
    return db_session.query(Notification).filter_by(user_id=user.id).order_by(Notification.id).all()


def _kinds(db_session, user):
    return [n.kind.value for n in _rows(db_session, user)]


class TestHidden:
    def test_needs_a_login(self, client):
        assert client.get("/feedback").status_code == 401
        assert client.get("/feedback/visibility").status_code == 401

    def test_hidden_by_default_for_the_team(self, client, auth, leader, alice):
        post = _post(client, auth(leader))
        member = auth(alice)
        assert client.get("/feedback/visibility", headers=member).json() == {"visible": False}
        calls = [
            ("get", "/feedback", None),
            ("get", "/feedback/similar?q=export", None),
            ("get", f"/feedback/{post['id']}", None),
            ("post", "/feedback", {"title": "x"}),
            ("patch", f"/feedback/{post['id']}", {"title": "y"}),
            ("post", f"/feedback/{post['id']}/vote", None),
            ("delete", f"/feedback/{post['id']}/vote", None),
            ("post", f"/feedback/{post['id']}/comments", {"body": "hi"}),
            ("post", f"/feedback/{post['id']}/task", {}),
        ]
        for method, path, body in calls:
            kwargs = {"json": body} if body is not None else {}
            assert getattr(client, method)(path, headers=member, **kwargs).status_code == 404, (method, path)

    def test_admin_uses_it_while_hidden(self, client, auth, leader):
        admin = auth(leader)
        post = _post(client, admin, body="Please")
        assert post["key"] == f"F-{post['id']}" and post["status"] == "new" and post["for_user"] is None
        assert [p["id"] for p in client.get("/feedback", headers=admin).json()] == [post["id"]]
        assert client.post(f"/feedback/{post['id']}/vote", headers=admin).json()["votes_count"] == 1

    def test_a_lead_who_is_not_admin_waits_too(self, client, auth, lead_only):
        assert client.get("/feedback", headers=auth(lead_only)).status_code == 404

    def test_admin_shows_it_and_hides_it_again(self, client, auth, leader, alice, db_session):
        admin, member = auth(leader), auth(alice)
        assert client.put("/feedback/visibility", headers=member, json={"visible": True}).status_code == 403
        r = client.put("/feedback/visibility", headers=admin, json={"visible": True})
        assert r.status_code == 200 and r.json() == {"visible": True}
        assert client.get("/feedback/visibility", headers=member).json() == {"visible": True}
        assert client.get("/feedback", headers=member).status_code == 200
        assert client.put("/feedback/visibility", headers=admin, json={"visible": False}).json() == {"visible": False}
        assert client.get("/feedback", headers=member).status_code == 404
        assert db_session.get(FeedbackSettings, 1).team_visible is False

    def test_a_token_cannot_flip_the_switch(self, client, leader, token):
        r = client.put("/feedback/visibility", headers=token(leader), json={"visible": True})
        assert r.status_code == 403

    def test_nobody_outside_the_admins_is_told_while_hidden(self, client, auth, leader, alice, lead_only, handles,
                                                            db_session):
        _post(client, auth(leader), body="@alice @lina what do you think", **{"for": "alice"})
        assert _rows(db_session, alice) == [] and _rows(db_session, lead_only) == []


class TestPostAndList:
    def test_post_list_and_filters(self, client, auth, shown, leader, alice, bob, handles):
        a, b = auth(alice), auth(bob)
        one = _post(client, a, "Dark mode for the board", type="suggestion")
        two = _post(client, b, "Login fails on Safari", type="bug", **{"for": "alice"})
        three = _post(client, b, "How do claims expire?", type="question")
        assert one["author"]["name"] == "Alice" and one["actor_kind"] == "human" and one["mine"] is True
        assert two["for_user"]["handle"] == "alice"

        def ids(**params):
            r = client.get("/feedback", headers=a, params=params)
            assert r.status_code == 200, r.text
            return [p["id"] for p in r.json()]

        assert ids(sort="new") == [three["id"], two["id"], one["id"]]
        assert ids(type="bug,question", sort="new") == [three["id"], two["id"]]
        assert ids(mine="true") == [one["id"]]
        assert ids(for_me="true") == [two["id"]]
        assert ids(q="safari") == [two["id"]]
        assert ids(state="done") == []
        assert client.get("/feedback", headers=a, params={"type": "idea"}).status_code == 422
        # An admin's "for me" also holds the posts addressed to nobody.
        r = client.get("/feedback", headers=auth(leader), params={"for_me": "true", "sort": "new"})
        assert [p["id"] for p in r.json()] == [three["id"], one["id"]]

    def test_paging_headers(self, client, auth, shown, alice):
        a = auth(alice)
        for n in range(3):
            _post(client, a, f"Idea number {n} about something else {n * 7}")
        r = client.get("/feedback", headers=a, params={"page": 1, "page_size": 2, "sort": "new"})
        assert len(r.json()) == 2 and r.headers["X-Total-Count"] == "3" and r.headers["X-Total-Pages"] == "2"

    def test_area_filter_and_unknown_area(self, client, auth, shown, leader, alice):
        r = client.post("/areas", headers=auth(leader), json={"name": "Payments"})
        assert r.status_code == 201, r.text
        slug = r.json()["slug"]
        a = auth(alice)
        post = _post(client, a, "Refund button", area=slug)
        _post(client, a, "Unrelated thing")
        assert post["area"]["slug"] == slug
        assert [p["id"] for p in client.get("/feedback", headers=a, params={"area": slug}).json()] == [post["id"]]
        assert client.post("/feedback", headers=a, json={"title": "x", "area": "nope-zzz"}).status_code == 422

    def test_for_must_be_a_person(self, client, auth, shown, alice):
        r = client.post("/feedback", headers=auth(alice), json={"title": "x", "for": "ghost"})
        assert r.status_code == 422 and "for" in r.json()["detail"]

    def test_text_checks_apply(self, client, auth, shown, alice):
        r = client.post("/feedback", headers=auth(alice), json={"title": "Server", "body": "it is at 10.1.2.3"})
        assert r.status_code == 422 and "IP address" in r.json()["detail"]

    def test_similar_open_posts(self, client, auth, shown, alice, bob):
        a = auth(alice)
        first = _post(client, a, "Export the task list as CSV")
        _post(client, a, "Dark mode")
        r = client.get("/feedback/similar", headers=auth(bob), params={"q": "CSV export of the task list"})
        assert r.status_code == 200, r.text
        assert [m["id"] for m in r.json()] == [first["id"]] and r.json()[0]["score"] >= 50
        again = _post(client, auth(bob), "Export task list as CSV")
        assert [m["id"] for m in again["similar"]] == [first["id"]]
        # A closed post is not offered.
        client.patch(f"/feedback/{first['id']}", headers=a, json={"status": "done"})
        client.patch(f"/feedback/{again['id']}", headers=auth(bob), json={"status": "done"})
        assert client.get("/feedback/similar", headers=a, params={"q": "Export the task list as CSV"}).json() == []

    def test_author_edits_while_new_only(self, client, auth, shown, leader, alice, bob):
        a = auth(alice)
        post = _post(client, a)
        r = client.patch(f"/feedback/{post['id']}", headers=a, json={"title": "Export as CSV", "body": "please"})
        assert r.status_code == 200 and r.json()["title"] == "Export as CSV"
        assert client.patch(f"/feedback/{post['id']}", headers=auth(bob), json={"title": "mine"}).status_code == 403
        client.patch(f"/feedback/{post['id']}", headers=auth(leader), json={"status": "seen"})
        assert client.patch(f"/feedback/{post['id']}", headers=a, json={"title": "late"}).status_code == 403
        # A lead reroutes it, and never rewrites the author's words.
        r = client.patch(f"/feedback/{post['id']}", headers=auth(leader), json={"type": "request"})
        assert r.status_code == 200 and r.json()["type"] == "request"
        assert client.patch(f"/feedback/{post['id']}", headers=auth(leader), json={"body": "x"}).status_code == 403

    def test_viewer_reads_and_writes_nothing(self, client, auth, shown, alice, viewer):
        post = _post(client, auth(alice))
        v = auth(viewer)
        assert client.get("/feedback", headers=v).status_code == 200
        detail = client.get(f"/feedback/{post['id']}", headers=v).json()
        assert detail["can_edit"] is False and detail["can_set_status"] is False
        assert client.post("/feedback", headers=v, json={"title": "x"}).status_code == 403
        assert client.post(f"/feedback/{post['id']}/vote", headers=v).status_code == 403
        assert client.post(f"/feedback/{post['id']}/comments", headers=v, json={"body": "hi"}).status_code == 403
        assert client.patch(f"/feedback/{post['id']}", headers=v, json={"status": "done"}).status_code == 403

    def test_ids_read_as_f_12(self, client, auth, shown, alice):
        post = _post(client, auth(alice))
        assert client.get(f"/feedback/F-{post['id']}", headers=auth(alice)).json()["id"] == post["id"]
        assert client.get("/feedback/F-999", headers=auth(alice)).status_code == 404
        assert client.get("/feedback/abc", headers=auth(alice)).status_code == 422


class TestVotes:
    def test_one_vote_per_person(self, client, auth, shown, alice, bob):
        post = _post(client, auth(alice))
        b = auth(bob)
        assert client.post(f"/feedback/{post['id']}/vote", headers=b).json()["votes_count"] == 1
        r = client.post(f"/feedback/{post['id']}/vote", headers=b)
        assert r.json()["votes_count"] == 1 and r.json()["voted"] is True
        detail = client.get(f"/feedback/{post['id']}", headers=b).json()
        assert [u["name"] for u in detail["voters"]] == ["Bob"] and detail["voted"] is True
        assert client.get(f"/feedback/{post['id']}", headers=auth(alice)).json()["voted"] is False
        r = client.delete(f"/feedback/{post['id']}/vote", headers=b)
        assert r.json()["votes_count"] == 0 and r.json()["voted"] is False
        assert client.delete(f"/feedback/{post['id']}/vote", headers=b).json()["votes_count"] == 0

    def test_most_votes_first(self, client, auth, shown, alice, bob):
        a = auth(alice)
        low = _post(client, a, "First idea about fonts")
        high = _post(client, a, "Second idea about exams")
        client.post(f"/feedback/{low['id']}/vote", headers=a)
        client.post(f"/feedback/{high['id']}/vote", headers=a)
        client.post(f"/feedback/{high['id']}/vote", headers=auth(bob))
        assert [p["id"] for p in client.get("/feedback", headers=a).json()] == [high["id"], low["id"]]

    def test_agents_do_not_vote(self, client, auth, shown, alice, token):
        post = _post(client, auth(alice))
        agent = token(alice, scopes=["feedback:read", "feedback:write"])
        r = client.post(f"/feedback/{post['id']}/vote", headers=agent)
        assert r.status_code == 403 and "Agents do not vote" in r.json()["detail"]
        assert client.delete(f"/feedback/{post['id']}/vote", headers=agent).status_code == 403


class TestComments:
    def test_reply_tells_author_and_voters_and_mentions(self, client, auth, shown, leader, alice, bob, carol, handles,
                                                        db_session):
        post = _post(client, auth(alice))
        client.post(f"/feedback/{post['id']}/vote", headers=auth(bob))
        r = client.post(f"/feedback/{post['id']}/comments", headers=auth(leader), json={"body": "Good idea, @carol?"})
        assert r.status_code == 201, r.text
        assert r.json()["notified"] == ["alice", "bob", "carol"] and r.json()["author"]["handle"] == "lead"
        assert _kinds(db_session, alice) == ["feedback_reply"]
        assert _kinds(db_session, bob) == ["feedback_reply"]
        assert _kinds(db_session, carol) == ["mention"]
        row = _rows(db_session, carol)[0]
        assert row.task_id is None and row.feedback_id == post["id"] and row.text == "Good idea, @carol?"
        # The lead answered a new post: it is seen now. Nobody hears about their own reply.
        detail = client.get(f"/feedback/{post['id']}", headers=auth(alice)).json()
        assert detail["status"] == "seen" and detail["comments_count"] == 1 and detail["last_reply_at"]
        assert [c["body"] for c in detail["comments"]] == ["Good idea, @carol?"]
        assert _kinds(db_session, leader) == ["feedback_new"]

    def test_author_reply_does_not_notify_the_author(self, client, auth, shown, leader, alice, db_session):
        post = _post(client, auth(alice))
        before = len(_rows(db_session, alice))
        client.post(f"/feedback/{post['id']}/comments", headers=auth(alice), json={"body": "More detail"})
        assert len(_rows(db_session, alice)) == before
        assert client.get(f"/feedback/{post['id']}", headers=auth(alice)).json()["status"] == "new"

    def test_recently_answered_sort(self, client, auth, shown, alice, bob):
        a = auth(alice)
        old = _post(client, a, "First idea about fonts")
        new = _post(client, a, "Second idea about exams")
        client.post(f"/feedback/{old['id']}/comments", headers=auth(bob), json={"body": "yes"})
        ids = [p["id"] for p in client.get("/feedback", headers=a, params={"sort": "answered"}).json()]
        assert ids == [old["id"], new["id"]]

    def test_blank_comment_refused(self, client, auth, shown, alice):
        post = _post(client, auth(alice))
        assert client.post(f"/feedback/{post['id']}/comments", headers=auth(alice), json={"body": "  "}).status_code == 422


class TestNewPostNotifications:
    def test_unaddressed_goes_to_admins_and_leads(self, client, auth, shown, leader, alice, bob, lead_only, db_session):
        _post(client, auth(alice))
        assert _kinds(db_session, leader) == ["feedback_new"]
        assert _kinds(db_session, lead_only) == ["feedback_new"]
        assert _rows(db_session, bob) == [] and _rows(db_session, alice) == []

    def test_addressed_goes_to_that_person_and_leads(self, client, auth, shown, leader, alice, bob, handles, db_session):
        _post(client, auth(alice), body="cc @carol", **{"for": "bob"})
        assert _kinds(db_session, bob) == ["feedback_new"]
        assert _kinds(db_session, leader) == ["feedback_new"]

    def test_mention_in_a_new_post(self, client, auth, shown, alice, carol, handles, db_session):
        _post(client, auth(alice), body="cc @carol")
        assert _kinds(db_session, carol) == ["mention"]


class TestStatus:
    def test_lead_statuses_and_required_reason(self, client, auth, shown, leader, alice, bob, db_session):
        post = _post(client, auth(alice))
        client.post(f"/feedback/{post['id']}/vote", headers=auth(bob))
        lead = auth(leader)
        url = f"/feedback/{post['id']}"
        assert client.patch(url, headers=lead, json={"status": "seen"}).json()["status"] == "seen"
        r = client.patch(url, headers=lead, json={"status": "declined"})
        assert r.status_code == 422 and "reason" in r.json()["detail"]
        r = client.patch(url, headers=lead, json={"status": "declined", "reason": "Out of scope this year"})
        assert r.status_code == 200 and r.json()["status_reason"] == "Out of scope this year"
        assert _kinds(db_session, alice) == ["feedback_status", "feedback_status"]
        assert _kinds(db_session, bob) == ["feedback_status", "feedback_status"]
        assert _rows(db_session, alice)[-1].text == "declined: Out of scope this year"
        assert client.get("/feedback", headers=lead).json() == []
        assert [p["id"] for p in client.get("/feedback", headers=lead, params={"state": "declined"}).json()] == [post["id"]]
        # Reopened: the reason goes.
        r = client.patch(url, headers=lead, json={"status": "new"})
        assert r.json()["status"] == "new" and r.json()["status_reason"] is None

    def test_planned_needs_a_task(self, client, auth, shown, leader, alice, make_task):
        post = _post(client, auth(alice))
        lead = auth(leader)
        url = f"/feedback/{post['id']}"
        assert client.patch(url, headers=lead, json={"status": "planned"}).status_code == 422
        task = make_task(title="CSV export")
        r = client.patch(url, headers=lead, json={"task_id": task.id})
        assert r.status_code == 200 and r.json()["status"] == "planned"
        assert r.json()["task"] == {"id": task.id, "key": f"HUB-{task.id}", "title": "CSV export", "status": "to_do"}
        assert client.get(f"/tasks/{task.id}", headers=lead).json()["from_feedback_id"] == post["id"]
        r = client.patch(url, headers=lead, json={"task_id": None})
        assert r.json()["status"] == "seen" and r.json()["task"] is None
        assert client.get(f"/tasks/{task.id}", headers=lead).json()["from_feedback_id"] is None
        assert client.patch(url, headers=lead, json={"task_id": 999}).status_code == 404
        assert client.patch(url, headers=auth(alice), json={"task_id": task.id}).status_code == 403

    def test_author_closes_or_withdraws_own(self, client, auth, shown, alice, bob):
        a = auth(alice)
        post = _post(client, a)
        url = f"/feedback/{post['id']}"
        assert client.patch(url, headers=a, json={"status": "seen"}).status_code == 403
        assert client.patch(url, headers=auth(bob), json={"status": "done"}).status_code == 403
        r = client.patch(url, headers=a, json={"status": "declined"})
        assert r.status_code == 200 and r.json()["status_reason"] == "Withdrawn by the author"
        # Closed: the author cannot reopen it.
        assert client.patch(url, headers=a, json={"status": "done"}).status_code == 403
        other = _post(client, a, "Another thing entirely")
        assert client.patch(f"/feedback/{other['id']}", headers=a, json={"status": "done"}).json()["status"] == "done"

    def test_duplicate_moves_votes(self, client, auth, shown, leader, alice, bob, carol, db_session):
        keep = _post(client, auth(alice), "Export the list as CSV")
        dup = _post(client, auth(bob), "CSV export please")
        client.post(f"/feedback/{keep['id']}/vote", headers=auth(bob))
        client.post(f"/feedback/{dup['id']}/vote", headers=auth(bob))
        client.post(f"/feedback/{dup['id']}/vote", headers=auth(carol))
        lead = auth(leader)
        url = f"/feedback/{dup['id']}"
        assert client.patch(url, headers=lead, json={"status": "duplicate"}).status_code == 422
        assert client.patch(url, headers=lead, json={"status": "duplicate", "duplicate_of": dup["id"]}).status_code == 422
        assert client.patch(url, headers=lead, json={"status": "seen", "duplicate_of": keep["id"]}).status_code == 422
        r = client.patch(url, headers=lead, json={"status": "duplicate", "duplicate_of": f"F-{keep['id']}"})
        assert r.status_code == 200, r.text
        assert r.json()["duplicate_of_id"] == keep["id"] and r.json()["votes_count"] == 0 and r.json()["voters"] == []
        kept = client.get(f"/feedback/{keep['id']}", headers=lead).json()
        assert kept["votes_count"] == 2 and sorted(u["name"] for u in kept["voters"]) == ["Bob", "Carol"]
        assert kept["duplicates"] == [dup["id"]]
        assert _rows(db_session, bob)[-1].text == f"duplicate of F-{keep['id']}"
        # A third post marked as a duplicate of the duplicate lands on the kept one; no loops.
        third = _post(client, auth(carol), "Yet another CSV wish")
        r = client.patch(f"/feedback/{third['id']}", headers=lead, json={"status": "duplicate", "duplicate_of": dup["id"]})
        assert r.json()["duplicate_of_id"] == keep["id"]
        r = client.patch(f"/feedback/{keep['id']}", headers=lead, json={"status": "duplicate", "duplicate_of": dup["id"]})
        assert r.status_code == 422


class TestMakeTask:
    def test_lead_makes_a_task(self, client, auth, shown, leader, alice, bob, db_session):
        post = _post(client, auth(alice), "Export the list as CSV", body=FEATURE, type="request")
        client.post(f"/feedback/{post['id']}/vote", headers=auth(bob))
        lead = auth(leader)
        r = client.post(f"/feedback/{post['id']}/task", headers=lead, json={})
        assert r.status_code == 201, r.text
        body = r.json()
        assert body["status"] == "planned" and body["task"]["title"] == "Export the list as CSV"
        task = client.get(f"/tasks/{body['task']['id']}", headers=lead).json()
        assert task["kind"] == "feature" and task["status"] == "to_do" and task["from_feedback_id"] == post["id"]
        assert f"From feedback F-{post['id']} by Alice." in task["description"]
        assert [e["event_type"] for e in task["events"]] == ["created"]
        assert _rows(db_session, alice)[-1].text == f"planned (HUB-{task['id']}): Export the list as CSV"
        assert _kinds(db_session, bob)[-1] == "feedback_status"
        # Once only.
        assert client.post(f"/feedback/{post['id']}/task", headers=lead, json={}).status_code == 409

    def test_the_task_checks_still_apply(self, client, auth, shown, leader, alice, db_session):
        post = _post(client, auth(alice), "Login fails on Safari", body="It just fails", type="bug")
        lead = auth(leader)
        r = client.post(f"/feedback/{post['id']}/task", headers=lead, json={})
        assert r.status_code == 422 and "Steps:" in r.json()["detail"]
        assert db_session.query(Task).count() == 0
        assert client.get(f"/feedback/{post['id']}", headers=lead).json()["status"] == "new"
        steps = "Steps:\n1. Open Safari\n\nExpected: the board\n\nActual: an error\n"
        r = client.post(f"/feedback/{post['id']}/task", headers=lead,
                        json={"description": steps, "status": "backlog", "priority": "high"})
        assert r.status_code == 201, r.text
        task = client.get(f"/tasks/{r.json()['task']['id']}", headers=lead).json()
        assert task["kind"] == "bug" and task["status"] == "backlog" and task["priority"] == "high"

    def test_question_becomes_a_chore_and_members_cannot(self, client, auth, shown, leader, alice):
        post = _post(client, auth(alice), "How do claims expire?", type="question")
        assert client.post(f"/feedback/{post['id']}/task", headers=auth(alice), json={}).status_code == 403
        r = client.post(f"/feedback/{post['id']}/task", headers=auth(leader), json={})
        assert r.status_code == 201, r.text
        task = client.get(f"/tasks/{r.json()['task']['id']}", headers=auth(leader)).json()
        assert task["kind"] == "chore"

    def test_not_from_a_duplicate(self, client, auth, shown, leader, alice):
        keep = _post(client, auth(alice), "Export the list as CSV")
        dup = _post(client, auth(alice), "CSV export please")
        lead = auth(leader)
        client.patch(f"/feedback/{dup['id']}", headers=lead, json={"status": "duplicate", "duplicate_of": keep["id"]})
        assert client.post(f"/feedback/{dup['id']}/task", headers=lead, json={}).status_code == 409


class TestTokens:
    def test_scopes_exist_and_new_personal_tokens_hold_them(self, client, auth, alice):
        scopes = client.get("/auth/scopes").json()
        assert "feedback:read" in scopes and "feedback:write" in scopes
        made = client.post("/auth/tokens", headers=auth(alice), json={"name": "cli"}).json()
        assert {"feedback:read", "feedback:write"} <= set(made["scopes"])

    def test_agent_posts_and_comments_under_its_name(self, client, auth, shown, leader, alice, token, db_session):
        agent = token(alice, scopes=["feedback:read", "feedback:write"])
        post = _post(client, agent, "The import script skips empty rows", type="bug")
        assert post["actor_kind"] == "agent" and post["agent_name"] == "laptop-claude"
        assert post["author"]["name"] == "Alice"
        r = client.post(f"/feedback/{post['id']}/comments", headers=agent, json={"body": "Seen again today"})
        assert r.status_code == 201 and r.json()["agent_name"] == "laptop-claude"
        # A feedback-only token reads the board and nothing else.
        assert client.get("/feedback", headers=agent).status_code == 200
        assert client.get(f"/feedback/{post['id']}", headers=agent).status_code == 200
        assert client.get("/tasks", headers=agent).status_code == 403
        # The author's own agent replied: the lead heard about the post only.
        assert _kinds(db_session, leader) == ["feedback_new"]

    def test_each_scope_is_checked(self, client, auth, shown, alice, token):
        post = _post(client, auth(alice))
        reader = token(alice, scopes=["feedback:read"])
        assert client.get("/feedback", headers=reader).status_code == 200
        assert client.post("/feedback", headers=reader, json={"title": "x"}).status_code == 403
        assert client.post(f"/feedback/{post['id']}/comments", headers=reader, json={"body": "x"}).status_code == 403
        tasks_only = token(alice, scopes=["tasks:read", "comments:write"])
        assert client.get("/feedback", headers=tasks_only).status_code == 403
        assert client.post("/feedback", headers=tasks_only, json={"title": "x"}).status_code == 403

    def test_a_write_needs_the_agent_name(self, client, shown, alice, token):
        nameless = token(alice, scopes=["feedback:write"], agent=None)
        assert client.post("/feedback", headers=nameless, json={"title": "x"}).status_code == 400

    def test_a_bot_holds_the_scopes_only_when_an_admin_gives_them(self, client, auth, shown, leader, alice, handles,
                                                                  db_session):
        admin = auth(leader)
        bot_id = client.post("/users", headers=admin, json={
            "name": "scanner", "email": "scan@bots.example.com", "account_type": "bot", "handle": "scanner",
        }).json()["id"]
        usual = client.post(f"/users/{bot_id}/tokens", headers=admin, json={"name": "t", "expires_days": 7}).json()
        assert not {"feedback:read", "feedback:write"} & set(usual["scopes"])
        h = {"Authorization": f"Bearer {usual['token']}", "X-Agent": "scan-1"}
        assert client.get("/feedback", headers=h).status_code == 403
        given = client.post(f"/users/{bot_id}/tokens", headers=admin, json={
            "name": "t2", "expires_days": 7, "scopes": ["tasks:read", "feedback:read", "feedback:write"]}).json()
        h = {"Authorization": f"Bearer {given['token']}", "X-Agent": "scan-1"}
        post = _post(client, h, "Nightly scan found a slow page", type="bug")
        assert post["agent_name"] == "scan-1" and post["author"]["name"] == "scanner"
        assert client.post(f"/feedback/{post['id']}/vote", headers=h).status_code == 403
        # A bot hears only when tagged.
        client.post(f"/feedback/{post['id']}/comments", headers=auth(alice), json={"body": "thanks"})
        assert db_session.query(Notification).filter_by(user_id=bot_id).count() == 0
        client.post(f"/feedback/{post['id']}/comments", headers=auth(alice), json={"body": "@scanner which page?"})
        assert [n.kind.value for n in db_session.query(Notification).filter_by(user_id=bot_id)] == ["mention"]

    def test_worker_bot_default_token_has_no_feedback_scopes(self, client, auth, leader):
        admin = auth(leader)
        bot_id = client.post("/users", headers=admin, json={
            "name": "worker", "email": "w@bots.example.com", "account_type": "bot", "handle": "worker",
            "sides": ["be"]}).json()["id"]
        assert client.patch(f"/users/{bot_id}", headers=admin, json={"can_work": True}).status_code == 200
        made = client.post(f"/users/{bot_id}/tokens", headers=admin, json={"name": "t", "expires_days": 7}).json()
        assert "tasks:write" in made["scopes"] and "feedback:write" not in made["scopes"]


class TestNotificationRows:
    def test_listed_without_a_task(self, client, auth, shown, leader, alice, db_session):
        post = _post(client, auth(alice), "Export the list as CSV", body="Please add it")
        lead = auth(leader)
        rows = client.get("/notifications", headers=lead, params={"expand": "task,thread"}).json()
        row = next(r for r in rows if r["kind"] == "feedback_new")
        assert row["task_id"] is None and row["feedback_id"] == post["id"]
        assert row["feedback"] == {"id": post["id"], "key": f"F-{post['id']}", "title": "Export the list as CSV",
                                   "status": "new", "type": "suggestion"}
        assert row["task_title"] == "Export the list as CSV" and row["task_status"] == "new"
        assert row["text"] == "Please add it" and row["task"] is None
        assert row["actions"][0] == {"label": "Open", "command": f"qhub feedback show F-{post['id']}"}
        assert client.get("/notifications/count", headers=lead).json() == {"unread": 1}
        assert client.post("/notifications/read", headers=lead, json={"ids": [row["id"]]}).json() == {"marked": 1}

    def test_task_rows_are_unchanged(self, client, auth, shown, leader, alice, handles, make_task):
        task = make_task(title="A task", assignee_1=alice)
        client.post(f"/tasks/{task.id}/comments", headers=auth(leader), json={"body": "@alice look"})
        _post(client, auth(leader), body="@alice and here")
        rows = client.get("/notifications", headers=auth(alice), params={"expand": "task"}).json()
        assert [(r["kind"], r["task_id"], r["feedback_id"]) for r in rows] == [
            ("mention", None, rows[0]["feedback_id"]), ("mention", task.id, None)]
        assert rows[1]["task"]["key"] == f"HUB-{task.id}" and rows[1]["feedback"] is None

    def test_hidden_again_keeps_the_row_without_its_text(self, client, auth, shown, leader, alice, handles, db_session):
        post = _post(client, auth(leader), "Secret plan", body="@alice read this")
        client.put("/feedback/visibility", headers=auth(leader), json={"visible": False})
        [row] = client.get("/notifications", headers=auth(alice)).json()
        assert row["text"] is None and row["task_title"] == f"F-{post['id']}"
        assert row["feedback"] == {"id": post["id"], "key": f"F-{post['id']}"}

    def test_email_for_a_feedback_row(self, client, auth, shown, leader, alice, db_session, monkeypatch):
        monkeypatch.setattr(settings, "smtp_host", "smtp.example.com")
        monkeypatch.setattr(settings, "smtp_from", "hub@example.com")
        monkeypatch.setattr(settings, "email_batch_seconds", 120)
        sent: list[dict] = []
        monkeypatch.setattr(mailer, "send_message", lambda to, subject, body, html=None: sent.append(
            {"to": to, "subject": subject, "body": body, "html": html}))
        post = _post(client, auth(alice), "Export the list as CSV", body="Please <b>add</b> it")
        factory = sessionmaker(bind=db_session.get_bind(), autoflush=False)
        assert mailer.run_once(now=utcnow() + timedelta(minutes=5), session_factory=factory) == 1
        [mail] = sent
        assert mail["to"] == "lead@example.com"
        assert mail["subject"] == f"[Team hub] Alice posted feedback: F-{post['id']} Export the list as CSV"
        assert f"/team-feedback?f={post['id']}" in mail["body"] and "> Please <b>add</b> it" in mail["body"]
        assert "Please &lt;b&gt;add&lt;/b&gt; it" in mail["html"] and "Open the post" in mail["html"]

    def test_email_is_skipped_when_the_board_was_hidden(self, client, auth, shown, leader, alice, handles, db_session,
                                                        monkeypatch):
        monkeypatch.setattr(settings, "smtp_host", "smtp.example.com")
        monkeypatch.setattr(settings, "smtp_from", "hub@example.com")
        sent: list = []
        monkeypatch.setattr(mailer, "send_message", lambda *a, **k: sent.append(a))
        _post(client, auth(leader), body="@alice read this")
        client.put("/feedback/visibility", headers=auth(leader), json={"visible": False})
        factory = sessionmaker(bind=db_session.get_bind(), autoflush=False)
        mailer.run_once(now=utcnow() + timedelta(minutes=5), session_factory=factory)
        assert sent == [] and _rows(db_session, alice)[0].email_state == "skipped"

    def test_settings_offer_the_feedback_kinds_only_when_shown(self, client, auth, leader, alice, db_session):
        member = auth(alice)
        prefs = client.get("/notifications/preferences", headers=member).json()
        assert not [k for k in prefs["available_kinds"] if k.startswith("feedback")]
        assert not [k for k in prefs["notify_kinds"] if k.startswith("feedback")]
        # Saving the form while hidden keeps the feedback emails on for later.
        client.patch("/notifications/preferences", headers=member, json={"notify_kinds": ["mention"]})
        db_session.expire_all()
        assert alice.notify_kinds == ["feedback_new", "feedback_reply", "feedback_status", "mention"]
        admin_prefs = client.get("/notifications/preferences", headers=auth(leader)).json()
        assert "feedback_new" in admin_prefs["available_kinds"]
        client.put("/feedback/visibility", headers=auth(leader), json={"visible": True})
        prefs = client.get("/notifications/preferences", headers=member).json()
        assert "feedback_reply" in prefs["available_kinds"] and "feedback_reply" in prefs["notify_kinds"]


def test_migration_keeps_notifications(tmp_path):
    """0016 rebuilds `notifications`: rows, ids and indexes survive, and a row may now have no task."""
    import importlib
    import sqlite3

    from alembic import command

    migrate = importlib.import_module("migrate")
    path = tmp_path / "hub.db"
    url = f"sqlite:///{path.as_posix()}"
    command.upgrade(migrate._config(url), "0015")
    conn = sqlite3.connect(path)
    conn.execute("INSERT INTO users (id, name, email, password_hash, role, is_active, created_at, sides, wip_limit, "
                 "roles, account_type, email_notifications, notify_kinds, can_work, logs_access) VALUES "
                 "(1, 'Lead', 'lead@example.com', 'x', 'leader', 1, '2026-09-20 10:00:00', '[]', 2, '[]', 'person', "
                 "1, '[]', 0, 1)")
    cols = [r[1] for r in conn.execute("PRAGMA table_info(tasks)")]
    conn.execute("INSERT INTO tasks (id, title, priority, status, points, created_by, created_at, updated_at) "
                 "VALUES (7, 'T', 'medium', 'to_do', 3, 1, '2026-09-21 09:00:00', '2026-09-21 09:00:00')"
                 if "version" not in cols else
                 "INSERT INTO tasks (id, title, priority, status, points, created_by, created_at, updated_at, version, "
                 "tags, areas, restricted, deploy_state, kind, created_kind, assign_only) VALUES (7, 'T', 'medium', "
                 "'to_do', 3, 1, '2026-09-21 09:00:00', '2026-09-21 09:00:00', 1, '[]', '[]', 0, 'none', 'task', "
                 "'human', 0)")
    conn.execute("INSERT INTO notifications (id, user_id, task_id, kind, actor_kind, for_agent, text, created_at, "
                 "email_state, email_attempts) VALUES (41, 1, 7, 'mention', 'human', 'cs-agent-a', 'hello', "
                 "'2026-09-22 10:00:00', 'sent', 1), (57, 1, 7, 'claim_idle', 'system', NULL, NULL, "
                 "'2026-09-23 10:00:00', 'skipped', 0)")
    conn.commit()
    conn.close()

    assert migrate.upgrade(url) == "0017"
    conn = sqlite3.connect(path)
    rows = conn.execute("SELECT id, user_id, task_id, feedback_id, kind, for_agent, text, email_state, email_attempts "
                        "FROM notifications ORDER BY id").fetchall()
    assert rows == [(41, 1, 7, None, "mention", "cs-agent-a", "hello", "sent", 1),
                    (57, 1, 7, None, "claim_idle", None, None, "skipped", 0)]
    indexes = {r[1] for r in conn.execute("PRAGMA index_list(notifications)")}
    assert {"ix_notifications_user_id", "ix_notifications_created_at", "ix_notifications_email_state",
            "ix_notifications_user_for_agent", "ix_notifications_feedback_id"} <= indexes
    assert "notifications_new" not in {r[0] for r in conn.execute("SELECT name FROM sqlite_master")}
    notnull = {r[1]: r[3] for r in conn.execute("PRAGMA table_info(notifications)")}
    assert notnull["task_id"] == 0 and notnull["user_id"] == 1
    assert conn.execute("SELECT id, team_visible FROM feedback_settings").fetchall() == [(1, 0)]
    # A new row takes the next id, not a reused one.
    conn.execute("INSERT INTO notifications (user_id, feedback_id, kind, actor_kind, created_at, email_state, "
                 "email_attempts) VALUES (1, NULL, 'feedback_new', 'human', '2026-09-24 10:00:00', 'skipped', 0)")
    assert conn.execute("SELECT MAX(id) FROM notifications").fetchone() == (58,)
    conn.close()
