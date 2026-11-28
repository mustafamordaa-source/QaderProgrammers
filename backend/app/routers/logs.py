"""Platform logs: Qader production and staging lines from Loki.

Who may read: members, leads and admins signed in on the web, and bots that
work tasks (`can_work`) through their token. Viewers and propose-only bots may
not. A lead can switch one account off (`PUT /users/{id}/logs-access`).

Every line is masked (see app.logmask) unless the reader is an admin. Each
query that reaches Loki is recorded in `log_queries`, and a person gets at most
LOGS_RATE_PER_MINUTE queries a minute.
"""

from __future__ import annotations

import time
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select

from app import loki, ratelimit
from app.config import settings
from app.deps import Auth, AuthCtx, DbSession, require_admin
from app.models import LogQuery, User

router = APIRouter(prefix="/logs", tags=["logs"])

NOT_CONFIGURED = "Logs are not configured on this hub yet. An admin sets the LOGS_* settings on the server."


def require_logs_reader(auth: AuthCtx) -> Auth:
    user = auth.user
    allowed = user.is_worker_bot if user.is_bot else (user.is_member or user.is_lead)
    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Logs are open to members, leads, admins and bots that work tasks",
        )
    if not user.logs_access:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Log reading is switched off for this account; ask a lead",
        )
    return auth


LogsReader = Annotated[Auth, Depends(require_logs_reader)]


def _require_configured() -> None:
    if not settings.logs_configured:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=NOT_CONFIGURED)


@router.get("/services")
def list_services(auth: LogsReader) -> dict:
    """Services to filter by: the friendly groups first, then single containers."""
    if not settings.logs_configured:
        return {"configured": False, "services": [], "detail": NOT_CONFIGURED}
    try:
        names = loki.containers()
    except loki.LokiError as exc:
        # The groups still work without the list; say why the containers are missing.
        return {"configured": True, "services": list(loki.SERVICE_GROUPS), "warning": str(exc)}
    return {"configured": True, "services": loki.groups_for(names) + names}


@router.get("")
def read_logs(
    auth: LogsReader,
    db: DbSession,
    env: Literal["prod", "staging"],
    service: Annotated[str | None, Query(max_length=64)] = None,
    level: Literal["error", "warning", "info", "all"] = "all",
    q: Annotated[str | None, Query(max_length=200)] = None,
    since: Literal["15m", "1h", "6h", "24h"] = "1h",
    limit: Annotated[int, Query(ge=1, le=500)] = 200,
    before: Annotated[str | None, Query(pattern=r"^\d{10,20}$")] = None,
) -> dict:
    _require_configured()
    service = (service or "").strip() or None
    text = (q or "").strip() or None
    if text and any(ch in text for ch in "\r\n\x00"):
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="q: one line of text")
    if service and service not in loki.SERVICE_GROUPS:
        if not loki.CONTAINER_RX.match(service):
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="service: unknown service")
        try:
            known = loki.containers()
        except loki.LokiError as exc:
            raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from None
        if service not in known:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="service: unknown service")

    ratelimit.hit(f"logs:{auth.user.id}", settings.logs_rate_per_minute)

    query = loki.build_query(env, service, level, text)
    masked = not auth.user.is_admin
    params = {"env": env, "service": service, "level": level, "q": text, "since": since,
              "limit": limit, "before": before}
    started = time.monotonic()
    outcome, lines, error = "ok", [], None
    try:
        lines = loki.query_lines(
            query,
            since=loki.SINCE_SECONDS[since],
            limit=limit,
            before=int(before) if before else None,
            masked=masked,
        )
    except loki.LokiError as exc:
        outcome, error = "error", str(exc)
    db.add(
        LogQuery(
            user_id=auth.user.id,
            actor_kind=auth.kind,
            agent_name=auth.agent,
            token_id=auth.token_id,
            env=env,
            params=params,
            line_count=len(lines),
            outcome=outcome,
            duration_ms=int((time.monotonic() - started) * 1000),
        )
    )
    db.commit()
    if error:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=error)

    return {
        "env": env,
        "since": since,
        "masked": masked,
        "lines": lines,
        # Pass as `before` for the next, older page; null when this was the last.
        "next_before": lines[-1]["ts"] if len(lines) >= limit else None,
        "query": query,
        "grafana_url": loki.grafana_explore_url(query, since),
    }


@router.get("/queries")
def recent_queries(
    db: DbSession,
    admin: User = Depends(require_admin),
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> list[dict]:
    """Admin: the latest log reads, newest first."""
    rows = db.scalars(select(LogQuery).order_by(LogQuery.id.desc()).limit(limit))
    return [
        {
            "id": r.id,
            "user": {"id": r.user.id, "name": r.user.name, "handle": r.user.handle},
            "actor_kind": r.actor_kind.value,
            "agent_name": r.agent_name,
            "env": r.env,
            "params": r.params,
            "line_count": r.line_count,
            "outcome": r.outcome,
            "duration_ms": r.duration_ms,
            "created_at": r.created_at.isoformat(),
        }
        for r in rows
    ]
