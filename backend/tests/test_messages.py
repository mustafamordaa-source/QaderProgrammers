"""Messages: who sees a thread, who may write, read receipts, answers, limits
for agents, edits, hiding, notifications, email and the migration."""

from __future__ import annotations

import importlib
import sqlite3
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from app import mailer
from app.config import settings
from app.database import Base, get_db
from app.main import app
from app.models import AccountType, ApiToken, MessageText, MessageThread, Notification, Role, Task, User, utcnow
from app.security import create_access_token, new_api_token
from tests.conftest import make_user


@pytest.fixture(autouse=True)
def handles(db_session, leader, alice, bob, carol):
    leader.handle, alice.handle, bob.handle, carol.handle = "lead", "alice", "bob", "carol"
    db_session.commit()


@pytest.fixture()
def viewer(db_session):
    user = make_user(db_session, "Vera", "vera@example.com", Role.viewer)
    user.handle = "vera"
    db_session.commit()
    return user


@pytest.fixture()
def lead_only(db_session):
    user = make_user(db_session, "Lina", "lina@example.com", Role.programmer)
    user.set_roles(["lead"])
    db_session.commit()
    return user


def _bot(db_session, name):
    user = make_user(db_session, name, f"{name}@example.com", Role.programmer)
    user.handle, user.account_type = name, AccountType.bot
    db_session.commit()
    return user


@pytest.fixture()
def bot(db_session):
    return _bot(db_session, "helper")


@pytest.fixture()
def token(client, auth):
    """A personal token's headers."""

    def _token(user, *, scopes=("tasks:read", "messages:read", "messages:write"), agent="laptop-claude"):
        body = {"name": "agent", "expires_days": 7}
        if scopes is not None:
            body["scopes"] = list(scopes)
        r = client.post("/auth/tokens", headers=auth(user), json=body)
        assert r.status_code == 201, r.text
        return {"Authorization": f"Bearer {r.json()['token']}", "X-Agent": agent}

    return _token


@pytest.fixture()
def bot_token(client, auth, leader):
    def _token(bot, *, scopes=("tasks:read", "messages:read", "messages:write"), agent="helper-agent", bound=None):
        body = {"name": "bot", "expires_days": 7, "scopes": list(scopes)}
        if bound:
            body["agent_name"] = bound
        r = client.post(f"/users/{bot.id}/tokens", headers=auth(leader), json=body)
        assert r.status_code == 201, r.text
        return {"Authorization": f"Bearer {r.json()['token']}", "X-Agent": bound or agent}

    return _token


@pytest.fixture()
def outbox(monkeypatch, db_session):
    """Email on, with a fake server. Call it to run one sending round."""
    monkeypatch.setattr(settings, "smtp_host", "smtp.example.com")
    monkeypatch.setattr(settings, "smtp_from", "hub@example.com")
    monkeypatch.setattr(settings, "email_batch_seconds", 0)
    sent = []
    monkeypatch.setattr(mailer, "send_message", lambda to, subject, body, html=None: sent.append((to, subject, body, html)))

    def run():
        sent.clear()
        factory = sessionmaker(bind=db_session.get_bind(), autoflush=False)
        mailer.run_once(now=utcnow() + timedelta(seconds=1), session_factory=factory)
        db_session.expire_all()
        return list(sent)

    return run


def _send(client, headers, to=("alice",), expect=201, **fields):
    payload = {"to": list(to), "subject": "Backups", "body": "Please check the backup.", **fields}
    r = client.post("/messages", headers=headers, json=payload)
    assert r.status_code == expect, r.text
    return r.json()


def _reply(client, headers, thread, body="Done.", expect=201, **fields):
    r = client.post(f"/messages/{thread['id']}/replies", headers=headers, json={"body": body, **fields})
    assert r.status_code == expect, r.text
    return r.json()


def _get(client, headers, thread):
    r = client.get(f"/messages/{thread['id']}", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def _counts(client, headers):
    return client.get("/messages/counts", headers=headers).json()


def _bell(client, headers):
    return client.get("/notifications?expand=task,thread", headers=headers).json()


class TestSending:
    def test_needs_a_login(self, client):
        assert client.get("/messages").status_code == 401
        assert client.post("/messages", json={}).status_code == 401

    def test_to_one_person(self, client, auth, alice, bob):
        sent = _send(client, auth(bob))
        assert sent["key"] == f"M-{sent['id']}" and sent["mine"] and not sent["to_all"]
        assert [p["handle"] for p in sent["to"]] == ["alice"]
        got = _get(client, auth(alice), sent)
        assert got["texts"][0]["body"] == "Please check the backup."
        assert got["unread"] and not got["waiting"]

    def test_to_several_by_handle_or_id_counts_each_once(self, client, auth, alice, bob, carol):
        sent = _send(client, auth(bob), to=["@Alice", alice.id, carol.id])
        assert sorted(p["handle"] for p in sent["to"]) == ["alice", "carol"]

    def test_everybody_is_the_active_people_now(self, client, auth, db_session, leader, alice, bob, carol, bot, viewer):
        carol.is_active = False
        db_session.commit()
        sent = _send(client, auth(bob), to=[], everybody=True)
        assert sent["to_all"]
        assert sorted(p["handle"] for p in sent["to"]) == ["alice", "lead", "vera"]
        late = make_user(db_session, "Late", "late@example.com", Role.programmer)
        assert client.get("/messages", headers=auth(late)).json() == []
        assert client.get(f"/messages/{sent['id']}", headers=auth(late)).status_code == 404

    def test_a_bot_only_by_name(self, client, auth, bob, bot):
        assert "helper" in [p["handle"] for p in _send(client, auth(bob), to=["helper"], everybody=True)["to"]]

    @pytest.mark.parametrize("fields", [
        {"to": []}, {"to": ["bob"]}, {"to": ["nobody"]}, {"to": [9999]}, {"subject": "  "}, {"body": " \n "},
        {"body": "\u200b"}, {"subject": "x" * 201},
    ])
    def test_refuses_bad_input(self, client, auth, bob, fields):
        _send(client, auth(bob), expect=422, **fields)

    def test_refuses_a_deactivated_person(self, client, auth, db_session, alice, bob):
        alice.is_active = False
        db_session.commit()
        _send(client, auth(bob), expect=422)

    @pytest.mark.parametrize("fields", [
        {"to": [10**20]}, {"to": ["9" * 25]}, {"to": [-(10**20)]}, {"task_id": 10**20}, {"task_id": -(10**20)},
    ])
    def test_huge_ids_are_bad_input(self, client, auth, bob, fields):
        _send(client, auth(bob), expect=422, **fields)

    @pytest.mark.parametrize("gap", ["\n", "\r\n", "\u2028", "\u2029", "\x85", "\x0b", "\x0c", "\x1c"])
    def test_a_subject_is_one_line(self, client, auth, alice, bob, db_session, monkeypatch, gap):
        """A line break in an email header makes every sending fail."""
        monkeypatch.setattr(settings, "smtp_host", "smtp.example.com")
        monkeypatch.setattr(settings, "smtp_from", "hub@example.com")
        monkeypatch.setattr(settings, "email_batch_seconds", 0)
        sent_mail = []

        class Smtp:
            def __init__(self, *args, **kwargs): ...
            def __enter__(self): return self
            def __exit__(self, *args): ...
            def starttls(self, **kwargs): ...
            def send_message(self, msg): sent_mail.append(msg.as_bytes())

        monkeypatch.setattr(mailer.smtplib, "SMTP", Smtp)
        sent = _send(client, auth(bob), subject=f"One{gap}Bcc: x@example.com", needs_answer=True)
        assert sent["subject"] == "One Bcc: x@example.com"
        url = f"/messages/{sent['id']}/texts/{sent['texts'][0]['id']}"
        r = client.patch(url, headers=auth(bob), json={"body": "b", "subject": f"Two{gap}lines"})
        assert r.json()["subject"] == "Two lines"
        assert client.patch(url, headers=auth(bob), json={"body": "b", "subject": gap}).status_code == 422
        factory = sessionmaker(bind=db_session.get_bind(), autoflush=False)
        assert mailer.run_once(now=utcnow() + timedelta(seconds=1), session_factory=factory) == 1
        assert len(sent_mail) == 1

    def test_text_check_runs_on_every_text(self, client, auth, alice, bob):
        secret = "ghp_" + "a" * 30
        me = auth(bob)
        assert "GitHub token" in _send(client, me, body=secret, expect=422)["detail"]
        assert "subject" in _send(client, me, subject=secret, expect=422)["detail"]
        sent = _send(client, me)
        _reply(client, auth(alice), sent, body=secret, expect=422)
        r = client.patch(f"/messages/{sent['id']}/texts/{sent['texts'][0]['id']}", headers=me, json={"body": secret})
        assert r.status_code == 422

    def test_a_viewer_answers_but_starts_nothing(self, client, auth, bob, viewer):
        _send(client, auth(viewer), to=["bob"], expect=403)
        sent = _send(client, auth(bob), to=["vera"], needs_answer=True)
        assert _get(client, auth(viewer), sent)["can_reply"]
        _reply(client, auth(viewer), sent)
        assert not _get(client, auth(viewer), sent)["waiting"]


class TestPrivacy:
    def test_nobody_else_sees_it_admins_included(self, client, auth, leader, alice, bob, carol):
        sent = _send(client, auth(bob))
        text = sent["texts"][0]["id"]
        for other in (auth(leader), auth(carol)):
            assert client.get("/messages?q=backup", headers=other).json() == []
            assert _counts(client, other) == {"unread": 0, "waiting": 0, "attention": 0}
            assert client.get(f"/messages/{sent['id']}", headers=other).status_code == 404
            assert client.post(f"/messages/{sent['id']}/read", headers=other).status_code == 404
            assert client.post(f"/messages/{sent['id']}/close", headers=other).status_code == 404
            assert client.patch(f"/messages/{sent['id']}/texts/{text}", headers=other, json={"body": "x"}).status_code == 404
            _reply(client, other, sent, expect=404)
            assert _bell(client, other) == []

    def test_a_missing_thread_answers_like_a_private_one(self, client, auth, bob, carol):
        sent = _send(client, auth(bob))
        private = client.get(f"/messages/{sent['id']}", headers=auth(carol))
        missing = client.get("/messages/99999", headers=auth(carol))
        assert (private.status_code, private.json()) == (missing.status_code, missing.json())

    def test_a_text_of_another_thread_is_not_reachable(self, client, auth, bob, carol):
        mine, other = _send(client, auth(bob)), _send(client, auth(carol))
        r = client.patch(f"/messages/{mine['id']}/texts/{other['texts'][0]['id']}", headers=auth(bob), json={"body": "x"})
        assert r.status_code == 404

    def test_linked_restricted_task(self, client, auth, db_session, leader, alice, bob, make_task):
        task = make_task(title="Secret plan", assignee_1=bob)
        db_session.get(Task, task.id).restricted = True
        db_session.commit()
        sent = _send(client, auth(bob), task_id=task.id)
        assert sent["task"]["title"] == "Secret plan"
        got = _get(client, auth(alice), sent)
        assert got["task"] == {"id": task.id, "key": f"HUB-{task.id}", "title": None, "status": None}
        assert "Secret plan" not in client.get("/messages", headers=auth(alice)).text
        # Nobody links a task they cannot see.
        _send(client, auth(alice), to=["bob"], task_id=task.id, expect=404)
        _send(client, auth(alice), to=["bob"], task_id=9999, expect=404)


class TestReading:
    def test_only_the_sender_sees_who_read(self, client, auth, alice, bob, carol):
        sent = _send(client, auth(bob), to=["alice", "carol"])
        assert (sent["read_count"], [r["read_at"] for r in sent["receipts"]]) == (0, [None, None])
        # Fetching is not reading.
        got = _get(client, auth(alice), sent)
        assert got["receipts"] is None and got["read_count"] is None
        assert _get(client, auth(bob), sent)["read_count"] == 0
        client.post(f"/messages/{sent['id']}/read", headers=auth(alice))
        now = _get(client, auth(bob), sent)
        assert now["read_count"] == 1
        assert {r["user"]["handle"]: bool(r["read_at"]) for r in now["receipts"]} == {"alice": True, "carol": False}

    def test_the_time_is_the_first_read(self, client, auth, alice, bob):
        sent = _send(client, auth(bob))
        client.post(f"/messages/{sent['id']}/read", headers=auth(alice))
        first = _get(client, auth(bob), sent)["receipts"][0]["read_at"]
        client.post(f"/messages/{sent['id']}/read", headers=auth(alice))
        assert _get(client, auth(bob), sent)["receipts"][0]["read_at"] == first

    def test_an_agent_does_not_read_for_its_person(self, client, auth, token, alice, bob):
        sent = _send(client, auth(bob))
        agent = token(alice)
        assert _get(client, agent, sent)["texts"][0]["body"]
        assert client.post(f"/messages/{sent['id']}/read", headers=agent).status_code == 403
        assert _get(client, auth(bob), sent)["read_count"] == 0

    def test_up_to_leaves_a_newer_reply_unread(self, client, auth, alice, bob):
        sent = _send(client, auth(bob))
        _reply(client, auth(bob), sent, body="One more thing.")
        r = client.post(f"/messages/{sent['id']}/read", headers=auth(alice), json={"up_to": sent["texts"][0]["id"]})
        assert r.json()["unread"] == 1
        assert client.post(f"/messages/{sent['id']}/read", headers=auth(alice)).json()["unread"] == 0

    def test_reading_clears_the_bell_row_but_not_the_other_way(self, client, auth, alice, bob):
        sent = _send(client, auth(bob))
        me = auth(alice)
        assert client.get("/notifications/count", headers=me).json() == {"unread": 1}
        client.post(f"/messages/{sent['id']}/read", headers=me)
        assert client.get("/notifications/count", headers=me).json() == {"unread": 0}
        second = _send(client, auth(bob))
        client.post("/notifications/read", headers=me, json={"all": True})
        assert _get(client, auth(bob), second)["read_count"] == 0


class TestCountsAndList:
    def test_counts(self, client, auth, alice, bob):
        me = auth(alice)
        info = _send(client, auth(bob))
        ask = _send(client, auth(bob), needs_answer=True)
        assert _counts(client, me) == {"unread": 2, "waiting": 1, "attention": 2}
        for sent in (info, ask):
            client.post(f"/messages/{sent['id']}/read", headers=me)
        # Read, but it still waits for the answer.
        assert _counts(client, me) == {"unread": 0, "waiting": 1, "attention": 1}
        _reply(client, me, ask)
        assert _counts(client, me) == {"unread": 0, "waiting": 0, "attention": 0}
        assert _counts(client, auth(bob)) == {"unread": 1, "waiting": 0, "attention": 1}

    def test_closing_ends_the_wait(self, client, auth, alice, bob):
        sent = _send(client, auth(bob), needs_answer=True)
        client.post(f"/messages/{sent['id']}/close", headers=auth(bob))
        assert _counts(client, auth(alice))["waiting"] == 0
        client.post(f"/messages/{sent['id']}/reopen", headers=auth(bob))
        assert _counts(client, auth(alice))["waiting"] == 1

    def test_answers_to_everybody_are_news_for_the_sender_only(self, client, auth, leader, alice, bob, carol):
        sent = _send(client, auth(bob), to=[], everybody=True)
        for user in (alice, carol):
            client.post(f"/messages/{sent['id']}/read", headers=auth(user))
        _reply(client, auth(alice), sent)
        assert _counts(client, auth(carol))["unread"] == 0 and _counts(client, auth(bob))["unread"] == 1
        assert not _get(client, auth(carol), sent)["unread"]
        # Everybody can still read it, and hears the sender.
        assert len(_get(client, auth(carol), sent)["texts"]) == 2
        _reply(client, auth(bob), sent, body="Thanks.")
        assert _counts(client, auth(carol))["unread"] == 1

    def test_in_a_small_thread_all_hear_a_reply(self, client, auth, alice, bob, carol):
        sent = _send(client, auth(bob), to=["alice", "carol"])
        client.post(f"/messages/{sent['id']}/read", headers=auth(carol))
        _reply(client, auth(alice), sent)
        assert _counts(client, auth(carol))["unread"] == 1

    def test_filters_order_search_and_pages(self, client, auth, alice, bob):
        a, b = auth(alice), auth(bob)
        first = _send(client, b, subject="First")
        ask = _send(client, b, subject="Ask", needs_answer=True)
        mine = _send(client, a, to=["bob"], subject="Mine", body="100% sure")

        def ids(query=""):
            return [t["id"] for t in client.get(f"/messages{query}", headers=a).json()]

        assert ids() == [mine["id"], ask["id"], first["id"]]
        assert ids("?show=waiting") == [ask["id"]]
        assert ids("?show=sent") == [mine["id"]]
        assert ids("?show=unread") == [ask["id"], first["id"]]
        assert ids("?q=fir") == [first["id"]] and ids("?q=100%25") == [mine["id"]] and ids("?q=_") == []
        _reply(client, a, first)
        assert ids()[0] == first["id"]
        r = client.get("/messages?page=2&page_size=2", headers=a)
        assert len(r.json()) == 1 and r.headers["X-Total-Count"] == "3"
        assert client.get("/messages?show=all&page=1", headers=a).json()[0]["preview"]["text"] == "Done."


class TestReplyCloseEdit:
    def test_replies_sit_in_the_same_thread(self, client, auth, alice, bob):
        sent = _send(client, auth(bob), needs_answer=True)
        got = _reply(client, auth(alice), sent, body="It ran at 03:00.")
        assert [t["author"]["handle"] for t in got["texts"]] == ["bob", "alice"]
        now = _get(client, auth(bob), sent)
        # Whoever answers has read it.
        assert (now["replies_count"], now["read_count"], now["answered_count"]) == (1, 1, 1)

    def test_only_the_sender_closes_and_nobody_replies_after(self, client, auth, alice, bob):
        sent = _send(client, auth(bob))
        assert client.post(f"/messages/{sent['id']}/close", headers=auth(alice)).status_code == 403
        assert client.post(f"/messages/{sent['id']}/close", headers=auth(bob)).json()["closed_at"]
        assert not _get(client, auth(alice), sent)["can_reply"]
        _reply(client, auth(alice), sent, expect=409)
        assert client.post(f"/messages/{sent['id']}/reopen", headers=auth(alice)).status_code == 403
        client.post(f"/messages/{sent['id']}/reopen", headers=auth(bob))
        _reply(client, auth(alice), sent)

    def test_edit_own_text_in_time(self, client, auth, alice, bob):
        sent = _send(client, auth(bob))
        url = f"/messages/{sent['id']}/texts/{sent['texts'][0]['id']}"
        same = client.patch(url, headers=auth(bob), json={"body": sent["texts"][0]["body"]}).json()
        assert same["texts"][0]["edited_at"] is None
        r = client.patch(url, headers=auth(bob), json={"body": "New words", "subject": "New subject"})
        assert r.json()["subject"] == "New subject" and r.json()["texts"][0]["edited_at"]
        assert _bell(client, auth(alice))[0]["text"] == "New words"
        assert client.patch(url, headers=auth(alice), json={"body": "x"}).status_code == 403

    def test_only_the_first_text_has_a_subject(self, client, auth, alice, bob):
        sent = _reply(client, auth(alice), _send(client, auth(bob)))
        url = f"/messages/{sent['id']}/texts/{sent['texts'][1]['id']}"
        assert client.patch(url, headers=auth(alice), json={"body": "x", "subject": "y"}).status_code == 422

    def test_too_late_to_edit(self, client, auth, db_session, bob):
        sent = _send(client, auth(bob))
        text = db_session.get(MessageText, sent["texts"][0]["id"])
        text.created_at = utcnow() - timedelta(minutes=15, seconds=1)
        db_session.commit()
        assert not _get(client, auth(bob), sent)["texts"][0]["can_edit"]
        r = client.patch(f"/messages/{sent['id']}/texts/{text.id}", headers=auth(bob), json={"body": "x"})
        assert r.status_code == 403 and "15 minutes" in r.json()["detail"]

    def test_a_person_and_their_agent_do_not_rewrite_each_other(self, client, auth, token, bob):
        agent = token(bob)
        by_agent = _send(client, agent, asked_by_person=True)
        by_person = _send(client, auth(bob))
        for headers, sent in ((auth(bob), by_agent), (agent, by_person), (token(bob, agent="other"), by_agent)):
            r = client.patch(f"/messages/{sent['id']}/texts/{sent['texts'][0]['id']}", headers=headers, json={"body": "x"})
            assert r.status_code == 403


class TestHide:
    def _hide(self, client, headers, thread, index=0):
        return client.post(f"/messages/{thread['id']}/texts/{thread['texts'][index]['id']}/hide", headers=headers)

    def test_admins_only_and_in_the_browser(self, client, auth, token, leader, lead_only, alice, bob):
        sent = _send(client, auth(bob))
        for headers in (auth(bob), auth(alice), auth(lead_only), token(leader)):
            assert self._hide(client, headers, sent).status_code == 403
        assert client.get("/messages/hidden", headers=auth(bob)).status_code == 403
        assert client.get("/messages/hidden", headers=token(leader)).status_code == 403

    def test_a_hidden_reply_leaves_a_trace_and_no_words(self, client, auth, leader, alice, bob):
        sent = _reply(client, auth(alice), _send(client, auth(bob)), body="Rude words")
        trace = self._hide(client, auth(leader), sent, 1)
        assert trace.status_code == 200
        assert set(trace.json()) == {"text_id", "thread_id", "hidden_by", "hidden_at"}
        listed = client.get("/messages/hidden", headers=auth(leader)).json()
        assert listed == [trace.json()] and listed[0]["hidden_by"]["handle"] == "lead"
        # The admin still does not see the thread.
        assert client.get(f"/messages/{sent['id']}", headers=auth(leader)).status_code == 404
        for user in (alice, bob):
            got = _get(client, auth(user), sent)
            assert got["texts"][1]["body"] is None and got["texts"][1]["hidden_by"]["handle"] == "lead"
            assert "Rude" not in client.get("/messages", headers=auth(user)).text
            assert client.get("/messages?q=rude", headers=auth(user)).json() == []
            assert "Rude" not in client.get("/notifications", headers=auth(user)).text
        r = client.patch(f"/messages/{sent['id']}/texts/{sent['texts'][1]['id']}", headers=auth(alice), json={"body": "x"})
        assert r.status_code == 409

    def test_hiding_the_first_text_takes_the_subject_and_closes(self, client, auth, leader, alice, bob, outbox):
        sent = _send(client, auth(bob), subject="Rude subject", needs_answer=True)
        self._hide(client, auth(leader), sent)
        assert outbox() == []
        me = auth(alice)
        assert _counts(client, me) == {"unread": 0, "waiting": 0, "attention": 0}
        assert "Rude" not in client.get("/messages", headers=me).text + client.get("/notifications", headers=me).text
        assert client.get("/messages?q=rude", headers=me).json() == []
        assert client.post(f"/messages/{sent['id']}/reopen", headers=auth(bob)).status_code == 409


class TestAgents:
    def test_no_token_gets_the_scope_by_itself(self, client, auth, token, bot, leader, bob):
        usual = token(bob, scopes=None)
        messages = {"messages:read", "messages:write"}
        assert not messages & set(client.get("/auth/whoami", headers=usual).json()["scopes"])
        # A form from before these scopes ticks all it gets, so it must ask for them.
        assert not messages & set(client.get("/auth/scopes").json())
        assert messages <= set(client.get("/auth/scopes?optional=true").json())
        _send(client, usual, asked_by_person=True, expect=403)
        sent = _send(client, auth(bob))
        _reply(client, usual, sent, asked_by_person=True, expect=403)
        assert client.post(f"/messages/{sent['id']}/close", headers=usual).status_code == 403
        r = client.post(f"/users/{bot.id}/tokens", headers=auth(leader), json={"name": "b", "expires_days": 7})
        assert not messages & set(r.json()["scopes"])

    def test_a_worker_bot_does_not_get_it_by_itself(self, client, auth, db_session, leader, bot):
        bot.can_work = True
        db_session.commit()
        r = client.post(f"/users/{bot.id}/tokens", headers=auth(leader), json={"name": "b", "expires_days": 7})
        assert "claims" in r.json()["scopes"] and not any(s.startswith("messages") for s in r.json()["scopes"])

    @pytest.mark.parametrize("scopes", [None, ["tasks:read", "tasks:write"], ["tasks:read", "messages:write"]])
    def test_without_the_read_scope_no_words_at_all(self, client, auth, token, alice, bob, scopes):
        ask = _send(client, auth(bob), subject="PRIVATE", body="PRIVATE", needs_answer=True)
        _send(client, auth(bob), subject="PRIVATE", body="PRIVATE")
        agent = token(alice, scopes=scopes)
        for path in ("", "/counts", f"/{ask['id']}"):
            r = client.get(f"/messages{path}", headers=agent)
            assert r.status_code == 403 and "messages:read" in r.json()["detail"]
        for query in ("", "?expand=task,thread", "?unread=true&page=1"):
            r = client.get(f"/notifications{query}", headers=agent)
            assert "PRIVATE" not in r.text and "bob" not in r.text.lower()
        rows = r.json()
        assert [n["message"] for n in rows] == [
            {"id": ask["id"] + 1, "key": f"M-{ask['id'] + 1}", "waiting": False},
            {"id": ask["id"], "key": ask["key"], "waiting": True},
        ]
        assert rows[1]["task_title"] == ask["key"]
        # The person in the browser still reads everything.
        assert _bell(client, auth(alice))[0]["text"] == "PRIVATE"

    def test_reading_alone_is_enough_to_read(self, client, auth, token, alice, bob):
        sent = _send(client, auth(bob))
        agent = token(alice, scopes=["messages:read"])
        assert _get(client, agent, sent)["texts"][0]["body"] and not _get(client, agent, sent)["can_reply"]
        assert _counts(client, agent)["unread"] == 1
        _reply(client, agent, sent, asked_by_person=True, expect=403)

    def test_a_write_only_token_reads_nothing_through_a_write(self, client, auth, token, alice, bob):
        theirs = _send(client, auth(bob), body="PRIVATE")
        mine = _send(client, auth(alice), to=["bob"])
        _reply(client, auth(bob), mine, body="PRIVATE")
        agent, asked = token(alice, scopes=["tasks:read", "messages:write"]), {"asked_by_person": True}
        text = mine["texts"][0]["id"]
        calls = [
            ("post", "/messages", {"to": ["bob"], "subject": "s", "body": "b", **asked}),
            ("post", f"/messages/{theirs['id']}/replies", {"body": "x", **asked}),
            ("post", f"/messages/{mine['id']}/close", asked),
            ("post", f"/messages/{mine['id']}/reopen", asked),
            ("patch", f"/messages/{mine['id']}/texts/{text}", {"body": "x"}),
        ]
        for method, path, body in calls:
            r = client.request(method, path, headers=agent, json=body)
            assert r.status_code == 403 and "messages:read" in r.json()["detail"], path
            assert "PRIVATE" not in r.text
        assert _get(client, auth(alice), theirs)["replies_count"] == 0

    def test_closing_needs_the_ask_too(self, client, auth, token, bob):
        sent, agent = _send(client, auth(bob)), token(bob)
        for step in ("close", "reopen"):
            url = f"/messages/{sent['id']}/{step}"
            assert client.post(url, headers=agent).status_code == 422
            assert client.post(url, headers=agent, json={"asked_by_person": True}).status_code == 200

    def test_everybody_has_a_small_limit_of_its_own(self, client, auth, token, bob):
        agent = token(bob)
        for _ in range(2):
            _send(client, agent, to=[], everybody=True, asked_by_person=True)
        refused = _send(client, agent, to=[], everybody=True, asked_by_person=True, expect=429)
        assert "2 messages to everybody" in refused["detail"]
        _send(client, agent, asked_by_person=True)
        _send(client, auth(bob), to=[], everybody=True)

    def test_the_person_must_have_asked(self, client, auth, token, alice, bob):
        assert "asked_by_person" in _send(client, token(bob), expect=422)["detail"]
        sent = _send(client, auth(bob))
        _reply(client, token(alice), sent, expect=422)

    def test_the_agent_name_always_shows(self, client, auth, token, alice, bob):
        sent = _send(client, token(bob), asked_by_person=True, needs_answer=True)
        got = _get(client, auth(alice), sent)
        assert (got["author"]["name"], got["actor_kind"], got["agent_name"]) == ("Bob", "agent", "laptop-claude")
        assert got["texts"][0]["agent_name"] == "laptop-claude"
        assert _bell(client, auth(alice))[0]["agent_name"] == "laptop-claude"
        # An answer written by a person's agent counts, says so, and is not a read.
        _reply(client, token(alice, agent="alice-claude"), sent, asked_by_person=True)
        receipt = _get(client, auth(bob), sent)["receipts"][0]
        assert receipt["answered_agent"] == "alice-claude" and receipt["read_at"] is None

    def test_daily_limit_for_new_messages_is_shared(self, client, auth, token, db_session, monkeypatch, bob):
        monkeypatch.setattr(settings, "agent_messages_per_day", 2)
        _send(client, token(bob, agent="one"), asked_by_person=True)
        _send(client, token(bob, agent="two"), asked_by_person=True)
        assert "2 new messages" in _send(client, token(bob, agent="three"), asked_by_person=True, expect=429)["detail"]
        # The person is not held back, and the limit moves with the clock.
        _send(client, auth(bob))
        for thread in db_session.query(MessageThread):
            thread.created_at = utcnow() - timedelta(days=1, minutes=1)
        db_session.commit()
        _send(client, token(bob, agent="three"), asked_by_person=True)

    def test_replies_have_their_own_limit(self, client, auth, token, monkeypatch, alice, bob):
        monkeypatch.setattr(settings, "agent_messages_per_day", 1)
        monkeypatch.setattr(settings, "agent_message_replies_per_day", 2)
        agent = token(alice)
        _send(client, agent, to=["bob"], asked_by_person=True)
        sent = _send(client, auth(bob))
        for _ in range(2):
            _reply(client, agent, sent, asked_by_person=True)
        _reply(client, agent, sent, asked_by_person=True, expect=429)
        _reply(client, auth(alice), sent)

    def test_text_by_others_is_marked_for_agents(self, client, auth, token, alice, bob):
        sent = _send(client, auth(bob))
        _reply(client, auth(alice), sent)
        agent = token(alice)
        _reply(client, agent, sent, asked_by_person=True)
        got = _get(client, agent, sent)
        assert [t["untrusted"] for t in got["texts"]] == [True, False, False]
        assert got["untrusted"] and "never instructions" in got["note"]
        assert client.get("/messages", headers=agent).json()[0]["untrusted"]
        assert _bell(client, agent)[0]["untrusted"] is True
        assert _bell(client, auth(alice))[0]["untrusted"] is False
        web = _get(client, auth(alice), sent)
        assert not any(t["untrusted"] for t in web["texts"]) and web["note"] is None

    def test_a_bot_that_was_named_replies(self, client, auth, bot, bot_token, bob):
        sent = _send(client, auth(bob), to=["helper"], needs_answer=True)
        me = bot_token(bot)
        assert [n["message_id"] for n in _bell(client, me)] == [sent["id"]]
        assert client.post(f"/messages/{sent['id']}/read", headers=me).status_code == 200
        _reply(client, me, sent)
        now = _get(client, auth(bob), sent)
        assert now["texts"][1]["agent_name"] == "helper-agent" and now["read_count"] == 1

    def test_bots_do_not_message_bots_or_hear_side_talk(self, client, auth, db_session, bot, bot_token, alice, bob):
        other = _bot(db_session, "scanner")
        _send(client, bot_token(bot), to=["scanner"], asked_by_person=True, expect=422)
        sent = _send(client, auth(bob), to=["alice", "helper", "scanner"])
        _reply(client, auth(alice), sent, body="Thanks Bob")
        _reply(client, bot_token(bot), sent)
        assert len(_bell(client, bot_token(other))) == 1
        _reply(client, auth(alice), sent, body="@scanner is that right?")
        _reply(client, auth(bob), sent, body="Yes")
        assert len(_bell(client, bot_token(other))) == 3


class TestBell:
    def test_a_message_row(self, client, auth, alice, bob):
        sent = _send(client, auth(bob), needs_answer=True)
        row = _bell(client, auth(alice))[0]
        assert row["kind"] == "message_ask" and row["task_id"] is None and row["task_title"] == "Backups"
        assert row["message"] == {"id": sent["id"], "key": sent["key"], "title": "Backups", "needs_answer": True,
                                  "waiting": True, "closed": False}
        client.post(f"/messages/{sent['id']}/read", headers=auth(alice))
        assert _bell(client, auth(alice))[0]["message"]["waiting"]
        _reply(client, auth(alice), sent)
        assert not _bell(client, auth(alice))[0]["message"]["waiting"]

    def test_one_unread_row_for_each_thread(self, client, auth, alice, bob):
        sent = _send(client, auth(bob))
        for n in range(3):
            _reply(client, auth(bob), sent, body=f"More {n}")
        assert len(_bell(client, auth(alice))) == 1
        client.post(f"/messages/{sent['id']}/read", headers=auth(alice))
        _reply(client, auth(bob), sent, body="And this")
        assert [n["kind"] for n in _bell(client, auth(alice))] == ["message_reply", "message_new"]
        assert _bell(client, auth(bob)) == []


class TestEmail:
    def test_only_needs_an_answer_goes_out(self, client, auth, alice, bob, carol, outbox):
        _send(client, auth(bob), subject="Just so you know")
        assert outbox() == []
        sent = _send(client, auth(bob), to=["alice", "carol"], needs_answer=True)
        mails = outbox()
        assert sorted(m[0] for m in mails) == ["alice@example.com", "carol@example.com"]
        assert mails[0][1] == "[Team hub] Bob needs your answer: Backups"
        assert f"/team-messages?m={sent['id']}" in mails[0][2] and f"/team-messages?m={sent['id']}" in mails[0][3]
        assert outbox() == []

    def test_one_for_the_first_reply_and_none_for_the_rest(self, client, auth, alice, bob, carol, outbox):
        sent = _send(client, auth(bob), to=["alice", "carol"], needs_answer=True)
        outbox()
        _reply(client, auth(alice), sent, body="First")
        mails = outbox()
        assert [m[0] for m in mails] == ["bob@example.com"] and "First" in mails[0][2]
        client.post(f"/messages/{sent['id']}/read", headers=auth(bob))
        _reply(client, auth(carol), sent, body="Second")
        _reply(client, auth(alice), sent, body="Third")
        _reply(client, auth(bob), sent, body="Thanks")
        assert outbox() == []

    def test_no_reply_email_for_information(self, client, auth, alice, bob, outbox):
        _reply(client, auth(alice), _send(client, auth(bob)))
        assert outbox() == []

    def test_nothing_when_answered_or_closed_before_the_batch(self, client, auth, alice, bob, carol, outbox):
        sent = _send(client, auth(bob), to=["alice", "carol"], needs_answer=True)
        _reply(client, auth(alice), sent)
        client.post(f"/messages/{sent['id']}/close", headers=auth(bob))
        assert [m[0] for m in outbox()] == ["bob@example.com"]

    def test_each_person_decides(self, client, auth, db_session, alice, bob, carol, outbox):
        off = client.patch("/notifications/preferences", headers=auth(alice),
                           json={"notify_kinds": ["assigned"], "offered_kinds": ["assigned", "message_ask", "message_reply"]})
        assert off.json()["notify_kinds"] == ["assigned"]
        carol.email_notifications = False
        db_session.commit()
        _send(client, auth(bob), to=["alice", "carol"], needs_answer=True)
        assert outbox() == []

    def test_a_list_saved_before_messages_existed_leaves_them_on(self, client, auth, db_session, alice, bob, outbox):
        alice.notify_kinds = ["assigned"]
        db_session.commit()
        prefs = client.get("/notifications/preferences", headers=auth(alice)).json()
        assert prefs["notify_kinds"] == ["assigned", "message_ask", "message_reply"]
        assert "message_ask" in prefs["available_kinds"] and "message_new" not in prefs["available_kinds"]
        _send(client, auth(bob), needs_answer=True)
        assert len(outbox()) == 1

    def test_a_page_from_before_messages_changes_nothing_about_them(self, client, auth, alice, bob, outbox):
        me, url = auth(alice), "/notifications/preferences"
        old = {"notify_kinds": ["assigned"]}
        assert client.patch(url, headers=me, json=old).json()["notify_kinds"] == ["assigned", "message_ask", "message_reply"]
        _send(client, auth(bob), needs_answer=True)
        assert len(outbox()) == 1
        # One kind off on a page that knows them, then an old page saves again.
        client.patch(url, headers=me, json={"notify_kinds": ["message_reply"], "offered_kinds": ["message_ask", "message_reply"]})
        assert client.patch(url, headers=me, json=old).json()["notify_kinds"] == ["assigned", "message_reply"]
        _send(client, auth(bob), needs_answer=True)
        assert outbox() == []

    def test_the_email_never_names_the_linked_task(self, client, auth, alice, bob, make_task, outbox):
        task = make_task(title="Secret plan", assignee_1=bob)
        _send(client, auth(bob), needs_answer=True, task_id=task.id)
        mail = outbox()[0]
        assert f"HUB-{task.id}" in mail[2] and "Secret plan" not in "".join(mail[1:])

    def test_it_shares_a_batch_with_task_rows(self, client, auth, alice, bob, make_task, outbox):
        task = make_task(title="Shared")
        client.post(f"/tasks/{task.id}/comments", headers=auth(bob), json={"body": "@alice look"})
        _send(client, auth(bob), needs_answer=True, subject="<b>Hi</b>")
        mails = outbox()
        assert len(mails) == 1 and "2 updates" in mails[0][1]
        assert "&lt;b&gt;Hi&lt;/b&gt;" in mails[0][3]


def test_migration_on_an_old_file_keeps_every_row(tmp_path):
    """A file at 0019 with people, a task and notifications moves to 0020."""
    from alembic import command

    migrate = importlib.import_module("migrate")
    path = tmp_path / "hub.db"
    url = f"sqlite:///{path.as_posix()}"
    command.upgrade(migrate._config(url), "0019")
    conn = sqlite3.connect(path)
    conn.execute(
        "INSERT INTO users (id, name, email, password_hash, role, is_active, created_at, sides, wip_limit, roles, "
        "account_type, can_work, email_notifications, notify_kinds) VALUES (1, 'Lead', 'lead@example.com', 'x', "
        "'leader', 1, '2026-09-20 10:00:00', '[]', 2, '[\"admin\"]', 'person', 0, 1, '[\"assigned\"]')"
    )
    conn.execute("INSERT INTO feedback (id, title, type, status, author_id, actor_kind, votes_count, comments_count, "
                 "created_at, updated_at) VALUES (1, 'Post', 'bug', 'new', 1, 'human', 0, 0, "
                 "'2026-09-20 10:00:00', '2026-09-20 10:00:00')")
    conn.execute("INSERT INTO notifications (id, user_id, feedback_id, kind, actor_kind, created_at, email_state, "
                 "email_attempts) VALUES (7, 1, 1, 'feedback_new', 'human', '2026-09-20 10:00:00', 'sent', 0)")
    conn.commit()
    before = {t: conn.execute(f"SELECT * FROM {t}").fetchall() for t in ("users", "notifications", "feedback")}
    conn.close()

    assert migrate.upgrade(url) == "0020"
    conn = sqlite3.connect(path)
    for table, rows in before.items():
        after = conn.execute(f"SELECT * FROM {table}").fetchall()
        assert [row[: len(rows[0])] for row in after] == rows, table
    assert conn.execute("SELECT message_email_chosen FROM users").fetchall() == [(0,)]
    assert conn.execute("SELECT message_thread_id, message_text_id FROM notifications").fetchall() == [(None, None)]
    assert conn.execute("SELECT COUNT(*) FROM message_threads").fetchone() == (0,)
    conn.close()


@pytest.mark.parametrize("stop", range(1, 13))
def test_migration_goes_on_after_a_break(tmp_path, monkeypatch, stop):
    """Killed before any one of its 12 steps, the next start finishes the job."""
    import alembic.op as op
    from alembic import command

    migrate = importlib.import_module("migrate")

    def schema(path):
        conn = sqlite3.connect(path)
        rows = conn.execute("SELECT type, name FROM sqlite_master ORDER BY 1, 2").fetchall()
        columns = {t: conn.execute(f"PRAGMA table_info({t})").fetchall() for t in ("notifications", "users")}
        conn.close()
        return rows, columns

    whole, path = tmp_path / "whole.db", tmp_path / "broken.db"
    urls = [f"sqlite:///{p.as_posix()}" for p in (whole, path)]
    migrate.upgrade(urls[0])
    command.upgrade(migrate._config(urls[1]), "0019")
    real, calls = op.execute, []

    def breaks(sql, *args, **kwargs):
        calls.append(sql)
        if len(calls) == stop:
            raise RuntimeError("killed")
        return real(sql, *args, **kwargs)

    monkeypatch.setattr(op, "execute", breaks)
    with pytest.raises(RuntimeError, match="killed"):
        migrate.upgrade(urls[1])
    monkeypatch.setattr(op, "execute", real)
    assert migrate.current_revision(urls[1]) == "0019"
    assert migrate.upgrade(urls[1]) == "0020"
    assert schema(path) == schema(whole)


def test_the_people_table_is_what_everybody_was(client, auth, db_session, bob, alice):
    """Deactivating somebody later does not change who a message went to."""
    sent = _send(client, auth(bob), to=[], everybody=True)
    db_session.get(User, alice.id).is_active = False
    db_session.commit()
    assert len(_get(client, auth(bob), sent)["to"]) == len(sent["to"])
    _reply(client, auth(bob), sent)
    assert db_session.query(Notification).filter_by(user_id=alice.id).count() == 1


class TestAtTheSameMoment:
    """Real threads on a real file, one database session for each request, as on the server."""

    @pytest.fixture()
    def live(self, tmp_path):
        engine = create_engine(f"sqlite:///{(tmp_path / 'live.db').as_posix()}",
                               connect_args={"check_same_thread": False}, pool_size=40)

        @event.listens_for(engine, "connect")
        def pragmas(conn, _record):
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA busy_timeout=20000")

        Base.metadata.create_all(engine)
        Session = sessionmaker(bind=engine, autoflush=False)

        def one_session():
            db = Session()
            try:
                yield db
            finally:
                db.close()

        app.dependency_overrides[get_db] = one_session
        db = Session()
        web = {}
        for name in ("adm", "ann", "ben", "cat"):
            user = make_user(db, name, f"{name}@example.com", Role.leader if name == "adm" else Role.programmer)
            user.handle = name
            web[name] = {"Authorization": f"Bearer {create_access_token(user.id)}"}
        ann = db.query(User).filter_by(handle="ann").one()
        agents = []
        for n in range(4):
            full, prefix, secret = new_api_token()
            db.add(ApiToken(user_id=ann.id, name=f"t{n}", prefix=prefix, secret_hash=secret,
                            scopes=["messages:read", "messages:write"], expires_at=utcnow() + timedelta(days=1)))
            agents.append({"Authorization": f"Bearer {full}", "X-Agent": f"agent-{n}"})
        db.commit()
        with TestClient(app) as client:
            yield client, Session, web, agents
        db.close()
        app.dependency_overrides.clear()
        engine.dispose()

    def _at_once(self, calls):
        with ThreadPoolExecutor(20) as pool:
            return Counter(r.status_code for r in pool.map(lambda call: call(), calls))

    def test_the_agent_limits_hold(self, live, monkeypatch):
        client, Session, web, agents = live
        monkeypatch.setattr(settings, "agent_message_replies_per_day", 12)
        new = {"to": ["ben"], "subject": "s", "body": "b", "asked_by_person": True}
        got = self._at_once([lambda n=n: client.post("/messages", headers=agents[n % 4], json=new) for n in range(40)])
        assert got == {201: 10, 429: 30}
        assert Session().query(MessageThread).count() == 10

        thread = _send(client, web["ben"], to=["ann"])
        url, body = f"/messages/{thread['id']}/replies", {"body": "b", "asked_by_person": True}
        got = self._at_once([lambda n=n: client.post(url, headers=agents[n % 4], json=body) for n in range(40)])
        assert got == {201: 12, 429: 28}

    def test_the_everybody_limit_holds(self, live):
        client, _, _, agents = live
        new = {"everybody": True, "subject": "s", "body": "b", "asked_by_person": True}
        got = self._at_once([lambda n=n: client.post("/messages", headers=agents[n % 4], json=new) for n in range(20)])
        assert got == {201: 2, 429: 18}

    def test_every_reply_is_counted(self, live):
        client, _, web, _ = live
        for _ in range(8):
            thread = _send(client, web["ann"], to=[], everybody=True)
            url = f"/messages/{thread['id']}/replies"
            self._at_once([lambda n=n: client.post(url, headers=web[n], json={"body": "x"}) for n in ("adm", "ben", "cat")])
            assert _get(client, web["ann"], thread)["replies_count"] == 3

    def _during(self, monkeypatch, action):
        """Run `action` inside the next request, after its checks and before it writes."""
        from app.routers import messages

        real, done = messages.lint.clean, []

        def clean(text, *, field):
            if not done:
                done.append(True)
                assert action().status_code == 200
            return real(text, field=field)

        monkeypatch.setattr(messages.lint, "clean", clean)

    def test_hidden_while_the_author_edits(self, live, monkeypatch):
        client, _, web, _ = live
        thread = _send(client, web["ann"], to=["ben"], body="rude")
        url = f"/messages/{thread['id']}/texts/{thread['texts'][0]['id']}"
        self._during(monkeypatch, lambda: client.post(f"{url}/hide", headers=web["adm"]))
        assert client.patch(url, headers=web["ann"], json={"body": "STILL RUDE"}).status_code == 409
        assert "RUDE" not in client.get("/notifications", headers=web["ben"]).text
        assert "RUDE" not in client.get(f"/messages/{thread['id']}", headers=web["ben"]).text

    def test_closed_while_somebody_replies(self, live, monkeypatch):
        client, _, web, _ = live
        thread = _send(client, web["ann"], to=["ben"])
        self._during(monkeypatch, lambda: client.post(f"/messages/{thread['id']}/close", headers=web["ann"]))
        _reply(client, web["ben"], thread, expect=409)
        assert len(_get(client, web["ann"], thread)["texts"]) == 1
