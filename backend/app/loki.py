"""Read Qader's Loki through Grafana's datasource proxy, server-side.

The hub holds the Grafana token and the Cloudflare Access service token in its
own environment (LOGS_* settings); callers never see them. Only `fetch` talks
to the network, so tests replace it.
"""

from __future__ import annotations

import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

from app.config import settings
from app.logmask import mask

# Friendly service names and the containers they cover (as in the CS qlogs tool).
SERVICE_GROUPS: dict[str, str] = {
    "backend": "qader_backend",
    "celery": "qader_celery_.*",
    "nginx": "qader_nginx",
    "frontend": "qader_frontend",
    "db": "qader_db|qader_pgbouncer|qader_db_backup",
    "redis": "qader_redis",
    "monitor": "qader_(loki|promtail|prometheus|grafana|cadvisor|node_exporter|flower)",
}
_GROUP_RX = [(re.compile("^(?:" + rx + ")$"), name) for name, rx in SERVICE_GROUPS.items()]
CONTAINER_RX = re.compile(r"^qader_[A-Za-z0-9_.-]{1,60}$")

# The `level` label values, lowest first; a level filter keeps that level and above.
LEVELS = ["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]
LEVEL_CHOICES = ("error", "warning", "info", "all")
SINCE_SECONDS = {"15m": 900, "1h": 3600, "6h": 6 * 3600, "24h": 24 * 3600}
MAX_LINE_CHARS = 8000


class LokiError(Exception):
    """Loki or Grafana failed, timed out, or answered with too much data."""


def logql_string(value: str) -> str:
    """A LogQL double-quoted string literal. JSON escaping is a subset of the
    Go string syntax LogQL reads, so quotes and backslashes cannot break out."""
    return json.dumps(value, ensure_ascii=False)


def build_query(env: str, service: str | None, level: str, text: str | None) -> str:
    if env == "staging":
        matchers = ['env="staging"', 'container=~"qader_.+"']
    else:
        # Lines shipped before the env label existed have none: count them as prod.
        matchers = ['container=~"qader_.+"', 'env=~"prod|"']
    if service:
        if service in SERVICE_GROUPS:
            matchers.append(f"container=~{logql_string(SERVICE_GROUPS[service])}")
        else:
            matchers.append(f"container={logql_string(service)}")
    if level != "all":
        wanted = LEVELS[LEVELS.index(level.upper()):]
        matchers.append(f'level=~"{"|".join(wanted)}"')
    query = "{" + ", ".join(matchers) + "}"
    if text:
        query += f" |= {logql_string(text)}"
    return query


def fetch(path: str, params: dict[str, str]) -> dict:
    """GET a Loki API path through Grafana. Raises LokiError on any failure."""
    url = (
        settings.logs_grafana_url.rstrip("/")
        + f"/api/datasources/proxy/uid/{urllib.parse.quote(settings.logs_loki_uid, safe='')}"
        + path
        + "?"
        + urllib.parse.urlencode(params)
    )
    headers = {
        "User-Agent": "taskflow-logs/1",
        "Accept": "application/json",
        "Authorization": f"Bearer {settings.logs_grafana_token}",
    }
    if settings.logs_cf_client_id:
        headers["CF-Access-Client-Id"] = settings.logs_cf_client_id
        headers["CF-Access-Client-Secret"] = settings.logs_cf_client_secret
    request = urllib.request.Request(url, headers=headers)
    limit = settings.logs_max_bytes
    try:
        with urllib.request.urlopen(request, timeout=settings.logs_timeout_seconds) as response:
            body = response.read(limit + 1)
    except urllib.error.HTTPError as exc:
        raise LokiError(f"Loki answered HTTP {exc.code}") from None
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        raise LokiError(f"Cannot reach Loki ({type(reason).__name__})") from None
    if len(body) > limit:
        raise LokiError("Loki sent more data than the hub reads; narrow the query")
    try:
        return json.loads(body.decode("utf-8", "replace"))
    except ValueError:
        raise LokiError("Loki answered with something that is not JSON") from None


# --- service list -------------------------------------------------------------

_services_lock = threading.Lock()
_services_cache: dict[str, object] = {"at": 0.0, "containers": None}


def containers() -> list[str]:
    """Container names Loki saw in the last 24 hours, cached."""
    now = time.monotonic()
    with _services_lock:
        cached = _services_cache["containers"]
        if cached is not None and now - float(_services_cache["at"]) < settings.logs_services_cache_seconds:
            return list(cached)  # type: ignore[arg-type]
    end = time.time()
    data = fetch(
        "/loki/api/v1/label/container/values",
        {"start": str(int((end - 86400) * 1e9)), "end": str(int(end * 1e9))},
    )
    values = data.get("data") if isinstance(data, dict) else None
    names = sorted({v for v in values or [] if isinstance(v, str) and CONTAINER_RX.match(v)})
    with _services_lock:
        _services_cache["at"] = now
        _services_cache["containers"] = names
    return list(names)


def reset_cache() -> None:
    with _services_lock:
        _services_cache["at"] = 0.0
        _services_cache["containers"] = None


def groups_for(names: list[str]) -> list[str]:
    """The friendly groups that cover at least one of these containers."""
    present = {name for rx, name in _GROUP_RX for c in names if rx.match(c)}
    return [g for g in SERVICE_GROUPS if g in present]


# --- lines ----------------------------------------------------------------------


def service_of(labels: dict) -> str:
    container = str(labels.get("container") or "")
    for rx, name in _GROUP_RX:
        if rx.match(container):
            return name
    return container or str(labels.get("service") or "?")


def _entry(ts_ns: int, line: str, labels: dict, masked: bool) -> dict:
    try:
        data = json.loads(line)
        if not isinstance(data, dict):
            raise ValueError
    except ValueError:
        data = None
    if data is None:
        message = line
        level = labels.get("level") or labels.get("detected_level") or ""
        logger = ""
        request_id = None
    else:
        message = str(data.get("message") or line)
        if data.get("exc_info"):
            message += "\n" + str(data["exc_info"])
        level = data.get("levelname") or labels.get("level") or labels.get("detected_level") or ""
        logger = str(data.get("name") or "")
        request_id = data.get("request_id")
    if len(message) > MAX_LINE_CHARS:
        message = message[:MAX_LINE_CHARS] + " [cut]"
    if masked:
        message = mask(message)
        logger = mask(logger)
    return {
        "ts": str(ts_ns),
        "time": datetime.fromtimestamp(ts_ns / 1e9, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
        "level": str(level).upper() or "-",
        "service": service_of(labels),
        "container": str(labels.get("container") or ""),
        "logger": logger,
        "request_id": str(request_id)[:64] if request_id else None,
        "message": message,
    }


def query_lines(query: str, *, since: int, limit: int, before: int | None, masked: bool) -> list[dict]:
    """The newest `limit` lines of the window, newest first."""
    now_ns = int(time.time() * 1e9)
    start = now_ns - since * 1_000_000_000
    end = min(before, now_ns) if before else now_ns
    if end <= start:
        return []
    data = fetch(
        "/loki/api/v1/query_range",
        {
            "query": query,
            "start": str(start),
            "end": str(end),
            "limit": str(limit),
            "direction": "backward",
        },
    )
    if not isinstance(data, dict) or data.get("status") not in (None, "success"):
        raise LokiError("Loki did not answer the query")
    rows: list[tuple[int, str, dict]] = []
    for stream in (data.get("data") or {}).get("result") or []:
        labels = stream.get("stream") or {}
        for value in stream.get("values") or []:
            try:
                ts = int(value[0])
            except (TypeError, ValueError, IndexError):
                continue
            # The cursor is exclusive: a line at the cursor time came on the last page.
            if before and ts >= before:
                continue
            rows.append((ts, str(value[1]), labels))
    rows.sort(key=lambda r: r[0], reverse=True)
    return [_entry(ts, line, labels, masked) for ts, line, labels in rows[:limit]]


def grafana_explore_url(query: str, since: str) -> str:
    """The same query in Grafana Explore."""
    uid = settings.logs_loki_uid
    panes = {
        "a": {
            "datasource": uid,
            "queries": [{"refId": "A", "expr": query, "queryType": "range",
                         "datasource": {"type": "loki", "uid": uid}}],
            "range": {"from": f"now-{since}", "to": "now"},
        }
    }
    return (
        settings.logs_grafana_url.rstrip("/")
        + "/explore?schemaVersion=1&orgId=1&panes="
        + urllib.parse.quote(json.dumps(panes, separators=(",", ":")), safe="")
    )
