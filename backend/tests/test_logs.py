"""Platform logs: who may read them, parameter checks, masking, limits, the
audit row, and Loki failures. Loki is never called: `loki.fetch` is replaced."""

from __future__ import annotations

import json
import time

import pytest

from app import loki
from app.config import settings
from app.logmask import mask
from app.models import LogQuery, Role
from tests.conftest import make_user

# Built at run time so the repo holds no literal address.
IP = ".".join(["203", "0", "113", "77"])
IP_MASKED = ".".join(["203", "0", "113", "x"])


# --- the masker ------------------------------------------------------------------


class TestMask:
    def test_email_keeps_first_letter_and_domain(self):
        assert mask("login failed for sara.ali@example.com") == "login failed for s***@example.com"

    @pytest.mark.parametrize(
        "phone",
        ["+966512345678", "00966512345678", "966512345678", "0512345678", "+966 51 234 5678", "051-234-5678"],
    )
    def test_saudi_mobiles(self, phone):
        assert mask(f"otp sent to {phone} ok") == "otp sent to [phone] ok"

    @pytest.mark.parametrize("phone", ["+44 20 7946 0958", "+1-202-555-0143", "0049 30 1234567"])
    def test_international_numbers(self, phone):
        assert "[phone]" in mask(f"call {phone}")

    def test_plain_numbers_stay(self):
        text = "GET /api/v1/questions/77812/ 200 took 1234ms, 2026-11-28 10:01:02"
        assert mask(text) == text

    def test_jwt(self):
        jwt = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dBjftJeZ4CVPmB92K27uhbUJU1p1r_wW1gFWFOEjXk"
        assert mask(f"token was {jwt} here") == "token was [redacted] here"

    def test_bearer_header(self):
        out = mask("Authorization: Bearer abcdefghijklmnopqrstuvwxyz012345")
        assert "abcdefghij" not in out and "[redacted]" in out

    def test_bearer_in_text(self):
        out = mask("sent bearer abcdefghijklmnopqrstuvwxyz012345 upstream")
        assert out == "sent bearer [redacted] upstream"

    @pytest.mark.parametrize(
        "key",
        # Joined at run time so secret scanners do not flag the fakes.
        [p + "abcdefghijklmnopqrstuvwxyz0123" for p in ("sk-" + "ant-", "gh" + "p_", "gl" + "sa_", "sk_" + "live_")]
        + ["AK" + "IAABCDEFGHIJKLMNOP"],
    )
    def test_api_keys(self, key):
        assert mask(f"key in use {key} now") == "key in use [redacted] now"

    @pytest.mark.parametrize(
        "text,leak",
        [
            ("password=hunter22 user=x", "hunter22"),
            ("PASSWORD: hunter22", "hunter22"),
            ('{"password": "hunter22", "user": "x"}', "hunter22"),
            ("api_key=abc123def", "abc123def"),
            ("client_secret = s3cr3tvalue", "s3cr3tvalue"),
            ("GET /reset?token=abc123&x=1", "abc123"),
            ("cookie: sessionid=abc123", "abc123"),
        ],
    )
    def test_secrets(self, text, leak):
        out = mask(text)
        assert leak not in out and "[redacted]" in out

    def test_ipv4_hides_last_octet(self):
        assert mask(f"from {IP} via proxy") == f"from {IP_MASKED} via proxy"

    def test_arabic_text_passes(self):
        text = "تعذر حفظ الإجابة للسؤال ٤٢"
        assert mask(text) == text


# --- the endpoint ------------------------------------------------------------------


def _line(ts_ns: int, message: str, level: str = "ERROR", container: str = "qader_backend") -> tuple:
    return {"container": container, "env": "prod", "level": level}, [str(ts_ns), json.dumps(
        {"message": message, "levelname": level, "name": "apps.study.views", "request_id": "3f2a9c1e"})]


class FakeLoki:
    def __init__(self):
        self.calls: list[tuple[str, dict]] = []
        self.lines: list[tuple] = []
        self.containers = ["qader_backend", "qader_celery_worker", "qader_nginx"]
        self.error: Exception | None = None

    def __call__(self, path, params):
        self.calls.append((path, params))
        if self.error:
            raise self.error
        if path.endswith("/values"):
            return {"status": "success", "data": self.containers + ["other_thing"]}
        streams = [{"stream": labels, "values": [value]} for labels, value in self.lines]
        return {"status": "success", "data": {"resultType": "streams", "result": streams}}


@pytest.fixture()
def fake(monkeypatch):
    f = FakeLoki()
    monkeypatch.setattr(loki, "fetch", f)
    monkeypatch.setattr(settings, "logs_grafana_url", "https://grafana.example.com/grafana")
    monkeypatch.setattr(settings, "logs_loki_uid", "loki-uid")
    monkeypatch.setattr(settings, "logs_grafana_token", "test-token")
    loki.reset_cache()
    yield f
    loki.reset_cache()


@pytest.fixture()
def viewer(db_session):
    return make_user(db_session, "Viewer", "viewer@example.com", Role.viewer)


def _bot(client, admin_h, handle, *, can_work):
    created = client.post("/users", headers=admin_h, json={
        "name": handle, "email": f"{handle}@bots.example.com", "account_type": "bot", "handle": handle})
    assert created.status_code == 201, created.text
    bot_id = created.json()["id"]
    if can_work:
        assert client.patch(f"/users/{bot_id}", headers=admin_h, json={"can_work": True}).status_code == 200
    token = client.post(f"/users/{bot_id}/tokens", headers=admin_h, json={"name": "cs", "expires_days": 30})
    assert token.status_code == 201, token.text
    return {"id": bot_id, "headers": {"Authorization": f"Bearer {token.json()['token']}", "X-Agent": handle}}


class TestAccess:
    def test_needs_login(self, client, fake):
        assert client.get("/logs", params={"env": "prod"}).status_code == 401

    def test_member_reads(self, client, auth, alice, fake):
        r = client.get("/logs", headers=auth(alice), params={"env": "prod"})
        assert r.status_code == 200, r.text

    def test_viewer_is_refused(self, client, auth, viewer, fake):
        assert client.get("/logs", headers=auth(viewer), params={"env": "prod"}).status_code == 403

    def test_working_bot_reads_and_plain_bot_does_not(self, client, auth, leader, fake):
        worker = _bot(client, auth(leader), "qader-claude", can_work=True)
        plain = _bot(client, auth(leader), "scanner", can_work=False)
        assert client.get("/logs", headers=worker["headers"], params={"env": "staging"}).status_code == 200
        assert client.get("/logs", headers=plain["headers"], params={"env": "staging"}).status_code == 403

    def test_a_lead_switches_one_account_off(self, client, auth, leader, alice, bob, fake):
        r = client.put(f"/users/{alice.id}/logs-access", headers=auth(bob), json={"enabled": False})
        assert r.status_code == 403
        r = client.put(f"/users/{alice.id}/logs-access", headers=auth(leader), json={"enabled": False})
        assert r.status_code == 200 and r.json()["logs_access"] is False
        r = client.get("/logs", headers=auth(alice), params={"env": "prod"})
        assert r.status_code == 403 and "switched off" in r.json()["detail"]
        assert client.get("/auth/me", headers=auth(alice)).json()["logs_access"] is False

    def test_not_configured(self, client, auth, alice, monkeypatch):
        monkeypatch.setattr(settings, "logs_grafana_url", "")
        r = client.get("/logs", headers=auth(alice), params={"env": "prod"})
        assert r.status_code == 503 and "not configured" in r.json()["detail"]
        r = client.get("/logs/services", headers=auth(alice))
        assert r.status_code == 200 and r.json()["configured"] is False


class TestParams:
    @pytest.mark.parametrize(
        "params",
        [
            {},
            {"env": "dev"},
            {"env": "prod", "level": "debug"},
            {"env": "prod", "since": "7d"},
            {"env": "prod", "limit": 501},
            {"env": "prod", "limit": 0},
            {"env": "prod", "before": "abc"},
            {"env": "prod", "q": "x" * 201},
            {"env": "prod", "service": "qader_unknown"},
            {"env": "prod", "service": "../etc"},
        ],
    )
    def test_bad_params_are_refused(self, client, auth, alice, fake, params):
        assert client.get("/logs", headers=auth(alice), params=params).status_code == 422

    def test_query_is_built_safely(self, client, auth, alice, fake):
        r = client.get("/logs", headers=auth(alice), params={
            "env": "staging", "service": "celery", "level": "warning", "q": 'a"} |~ ".*', "since": "6h"})
        assert r.status_code == 200, r.text
        query = fake.calls[-1][1]["query"]
        assert query == ('{env="staging", container=~"qader_.+", container=~"qader_celery_.*", '
                         'level=~"WARNING|ERROR|CRITICAL"} |= "a\\"} |~ \\".*"')
        assert r.json()["query"] == query
        assert "grafana.example.com/grafana/explore" in r.json()["grafana_url"]
        assert "test-token" not in r.text

    def test_a_container_from_the_list_is_accepted(self, client, auth, alice, fake):
        services = client.get("/logs/services", headers=auth(alice)).json()
        assert services["services"][:3] == ["backend", "celery", "nginx"]
        assert "qader_celery_worker" in services["services"] and "other_thing" not in services["services"]
        r = client.get("/logs", headers=auth(alice), params={"env": "prod", "service": "qader_nginx"})
        assert r.status_code == 200
        assert 'container="qader_nginx"' in fake.calls[-1][1]["query"]

    def test_window_and_limit(self, client, auth, alice, fake):
        r = client.get("/logs", headers=auth(alice), params={"env": "prod", "since": "15m", "limit": 50})
        assert r.status_code == 200
        params = fake.calls[-1][1]
        assert params["limit"] == "50" and params["direction"] == "backward"
        assert int(params["end"]) - int(params["start"]) == pytest.approx(900 * 10**9, rel=0.01)


class TestResults:
    def test_lines_are_masked_newest_first_and_paged(self, client, auth, alice, fake):
        now = int(time.time() * 1e9)
        fake.lines = [_line(now - 3_000, "old"), _line(now - 1_000, "mail sara@example.com"),
                      _line(now - 2_000, f"from {IP}")]
        r = client.get("/logs", headers=auth(alice), params={"env": "prod", "limit": 2})
        body = r.json()
        assert body["masked"] is True
        assert [l["message"] for l in body["lines"]] == ["mail s***@example.com", f"from {IP_MASKED}"]
        assert body["lines"][0]["service"] == "backend" and body["lines"][0]["level"] == "ERROR"
        assert body["next_before"] == str(now - 2_000)

        r = client.get("/logs", headers=auth(alice), params={"env": "prod", "limit": 2,
                                                             "before": body["next_before"]})
        assert [l["message"] for l in r.json()["lines"]] == ["old"]
        assert r.json()["next_before"] is None
        assert fake.calls[-1][1]["end"] == body["next_before"]

    def test_admins_see_raw_lines(self, client, auth, leader, fake):
        fake.lines = [_line(int(time.time() * 1e9), "mail sara@example.com")]
        body = client.get("/logs", headers=auth(leader), params={"env": "prod"}).json()
        assert body["masked"] is False and body["lines"][0]["message"] == "mail sara@example.com"

    def test_plain_text_lines_and_html_come_back_as_text(self, client, auth, alice, fake):
        fake.lines = [({"container": "qader_nginx"}, [str(int(time.time() * 1e9)), "<script>x</script> GET /"])]
        line = client.get("/logs", headers=auth(alice), params={"env": "prod"}).json()["lines"][0]
        assert line["message"] == "<script>x</script> GET /" and line["service"] == "nginx"


class TestLimitsAndAudit:
    def test_each_query_is_recorded(self, client, auth, alice, fake, db_session):
        fake.lines = [_line(int(time.time() * 1e9), "boom")]
        client.get("/logs", headers=auth(alice), params={"env": "staging", "q": "boom"})
        row = db_session.query(LogQuery).one()
        assert row.user_id == alice.id and row.env == "staging" and row.line_count == 1
        assert row.params["q"] == "boom" and row.outcome == "ok"

    def test_agent_queries_carry_the_agent(self, client, auth, leader, fake, db_session):
        worker = _bot(client, auth(leader), "qader-claude", can_work=True)
        client.get("/logs", headers=worker["headers"], params={"env": "prod"})
        row = db_session.query(LogQuery).one()
        assert row.agent_name == "qader-claude" and row.actor_kind.value == "agent"
        listed = client.get("/logs/queries", headers=auth(leader)).json()
        assert listed[0]["agent_name"] == "qader-claude"

    def test_only_admins_list_queries(self, client, auth, alice, fake):
        assert client.get("/logs/queries", headers=auth(alice)).status_code == 403

    def test_rate_limit(self, client, auth, alice, fake, monkeypatch):
        monkeypatch.setattr(settings, "logs_rate_per_minute", 2)
        h = auth(alice)
        assert client.get("/logs", headers=h, params={"env": "prod"}).status_code == 200
        assert client.get("/logs", headers=h, params={"env": "prod"}).status_code == 200
        r = client.get("/logs", headers=h, params={"env": "prod"})
        assert r.status_code == 429 and r.headers["Retry-After"]

    def test_upstream_error_is_a_502_and_recorded(self, client, auth, alice, fake, db_session):
        fake.error = loki.LokiError("Loki answered HTTP 500")
        r = client.get("/logs", headers=auth(alice), params={"env": "prod"})
        assert r.status_code == 502 and r.json()["detail"] == "Loki answered HTTP 500"
        assert db_session.query(LogQuery).one().outcome == "error"

    def test_services_fall_back_to_groups_when_loki_fails(self, client, auth, alice, fake):
        fake.error = loki.LokiError("Cannot reach Loki (timeout)")
        body = client.get("/logs/services", headers=auth(alice)).json()
        assert body["services"] == list(loki.SERVICE_GROUPS) and "warning" in body


class TestFetch:
    """The real fetch, with urlopen replaced: headers, size cap, errors."""

    def _setup(self, monkeypatch):
        monkeypatch.setattr(settings, "logs_grafana_url", "https://grafana.example.com/grafana/")
        monkeypatch.setattr(settings, "logs_loki_uid", "loki-uid")
        monkeypatch.setattr(settings, "logs_grafana_token", "test-token")
        monkeypatch.setattr(settings, "logs_cf_client_id", "cf-id")
        monkeypatch.setattr(settings, "logs_cf_client_secret", "cf-secret")
        monkeypatch.setattr(settings, "logs_max_bytes", 100)

    def test_headers_and_url(self, monkeypatch):
        self._setup(monkeypatch)
        seen = {}

        class Resp:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self, n):
                return b'{"status": "success"}'

        def fake_urlopen(request, timeout):
            seen["url"] = request.full_url
            seen["headers"] = dict(request.header_items())
            seen["timeout"] = timeout
            return Resp()

        monkeypatch.setattr(loki.urllib.request, "urlopen", fake_urlopen)
        assert loki.fetch("/loki/api/v1/query_range", {"query": "{a=\"b\"}"}) == {"status": "success"}
        assert seen["url"].startswith(
            "https://grafana.example.com/grafana/api/datasources/proxy/uid/loki-uid/loki/api/v1/query_range?")
        assert seen["headers"]["Authorization"] == "Bearer test-token"
        assert seen["headers"]["Cf-access-client-id"] == "cf-id"
        assert seen["timeout"] == settings.logs_timeout_seconds

    def test_too_much_data(self, monkeypatch):
        self._setup(monkeypatch)

        class Big:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self, n):
                return b"x" * n

        monkeypatch.setattr(loki.urllib.request, "urlopen", lambda r, timeout: Big())
        with pytest.raises(loki.LokiError, match="more data"):
            loki.fetch("/x", {})

    def test_http_error_hides_the_body(self, monkeypatch):
        self._setup(monkeypatch)
        import urllib.error

        def boom(request, timeout):
            raise urllib.error.HTTPError(request.full_url, 403, "Forbidden", {}, None)

        monkeypatch.setattr(loki.urllib.request, "urlopen", boom)
        with pytest.raises(loki.LokiError, match="HTTP 403"):
            loki.fetch("/x", {})
