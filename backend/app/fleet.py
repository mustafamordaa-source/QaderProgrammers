"""The agent fleet view: the run mode and the registered agent seats, as the
coding server last pushed them (POST /claude/fleet, every few minutes).

- The hub keeps each push for `claude_fleet_keep_hours`; the newest row is the
  live view. Nothing else is stored per seat or per task.
- Admins read it on the Claude logins page (GET /claude/fleet).
- A task claimed by an agent that has a seat shows the seat's role and mode to
  admins (`seat` on the task). The label comes from the newest push each time,
  so it changes when the fleet changes and never needs a migration of tasks.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.config import settings
from app.models import ClaudeFleetSnapshot, utcnow

MODES = ("light", "default", "max", "max+")
MAX_SEATS = 300
# Per-request cache key in Session.info: the newest snapshot's labels.
_CACHE = "fleet_labels"


def naive_utc(value) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def iso(dt: datetime | None) -> str | None:
    return dt.isoformat() + "Z" if dt else None


def _text(value, limit: int) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text[:limit] or None


def _iso_text(value) -> str | None:
    dt = naive_utc(value)
    return iso(dt) if dt else None


def clean_mode(raw) -> dict:
    raw = raw if isinstance(raw, dict) else {}
    return {
        "mode": _text(raw.get("mode"), 20) or "default",
        "why": _text(raw.get("why"), 500),
        "since": _iso_text(raw.get("since")),
        "forced_until": _iso_text(raw.get("forced_until")),
        "forced_by": _text(raw.get("forced_by"), 80),
    }


def clean_seat(raw) -> dict | None:
    if not isinstance(raw, dict) or not _text(raw.get("name"), 80):
        return None
    reach = raw.get("reach")
    if isinstance(reach, dict):
        reach = {str(k)[:20]: str(v)[:400] for k, v in list(reach.items())[:6] if v is not None}
    else:
        reach = {"message": str(reach)[:400]} if reach else {}
    aliases = raw.get("aliases") if isinstance(raw.get("aliases"), list) else []
    return {
        "name": _text(raw.get("name"), 80),
        "server": _text(raw.get("server"), 40) or "?",
        "role": _text(raw.get("role"), 40) or "?",
        "state": _text(raw.get("state"), 20) or "?",
        "account": _text(raw.get("account"), 40),
        "mode": _text(raw.get("mode"), 30),
        "task": _text(raw.get("task"), 200),
        "progress_at": _iso_text(raw.get("progress_at")),
        "owner": _text(raw.get("owner"), 120),
        "reach": reach,
        "hub_agent": _text(raw.get("hub_agent"), 80),
        "aliases": [str(a)[:80] for a in aliases[:8] if a],
    }


def store(db: Session, payload: dict) -> ClaudeFleetSnapshot:
    """Save one push and drop pushes older than the keep window. The caller commits."""
    seats_in = payload.get("seats") or []
    if not isinstance(seats_in, list):
        raise ValueError("seats must be a list")
    if len(seats_in) > MAX_SEATS:
        raise ValueError(f"At most {MAX_SEATS} seats per push")
    seats = [s for s in (clean_seat(x) for x in seats_in) if s is not None]
    try:
        unregistered = max(0, int(payload.get("unregistered") or 0))
    except (TypeError, ValueError):
        raise ValueError("unregistered must be a number") from None
    now = utcnow()
    row = ClaudeFleetSnapshot(
        received_at=now,
        sent_at=naive_utc(payload.get("sent_at")),
        mode=clean_mode(payload.get("mode")),
        seats=seats,
        unregistered=unregistered,
    )
    db.add(row)
    db.execute(delete(ClaudeFleetSnapshot).where(
        ClaudeFleetSnapshot.received_at < now - timedelta(hours=settings.claude_fleet_keep_hours)))
    db.info.pop(_CACHE, None)
    return row


def latest(db: Session) -> ClaudeFleetSnapshot | None:
    # Newest by the sender's clock: a retried older push must not replace a newer one.
    return db.scalar(select(ClaudeFleetSnapshot).order_by(
        ClaudeFleetSnapshot.sent_at.desc().nulls_last(), ClaudeFleetSnapshot.id.desc()).limit(1))


def is_stale(row: ClaudeFleetSnapshot | None, now: datetime | None = None) -> bool:
    if row is None:
        return True
    now = now or utcnow()
    return now - row.received_at > timedelta(minutes=settings.claude_fleet_stale_minutes)


def snapshot_out(row: ClaudeFleetSnapshot | None) -> dict | None:
    if row is None:
        return None
    return {
        "received_at": iso(row.received_at),
        "sent_at": iso(row.sent_at),
        "mode": row.mode or {},
        "seats": row.seats or [],
        "unregistered": row.unregistered,
    }


def history(db: Session, hours: int) -> list[dict]:
    """One short line per push, newest first: mode, seat counts, unregistered."""
    since = utcnow() - timedelta(hours=max(1, min(hours, settings.claude_fleet_keep_hours)))
    rows = db.scalars(select(ClaudeFleetSnapshot).where(ClaudeFleetSnapshot.received_at >= since)
                      .order_by(ClaudeFleetSnapshot.id.desc()))
    out = []
    for r in rows:
        seats = r.seats or []
        out.append({
            "at": iso(r.received_at),
            "mode": (r.mode or {}).get("mode"),
            "seats": len(seats),
            "running": sum(1 for s in seats if s.get("state") in ("run", "up")),
            "absent": sum(1 for s in seats if s.get("state") == "ABSENT"),
            "unregistered": r.unregistered,
        })
    return out


def labels(db: Session) -> dict[str, dict]:
    """Hub agent name -> the seat label, from the newest push. Cached for the request."""
    if _CACHE in db.info:
        return db.info[_CACHE]
    row = latest(db)
    out: dict[str, dict] = {}
    if row is not None:
        stale = is_stale(row)
        fleet_mode = (row.mode or {}).get("mode")
        for seat in row.seats or []:
            label = {
                "seat": seat.get("name"),
                "role": seat.get("role"),
                "mode": seat.get("mode") or fleet_mode,
                "state": seat.get("state"),
                "as_of": iso(row.received_at),
                "stale": stale,
            }
            for key in [seat.get("hub_agent"), *(seat.get("aliases") or [])]:
                if key and key not in out:
                    out[key] = label
    db.info[_CACHE] = out
    return out
