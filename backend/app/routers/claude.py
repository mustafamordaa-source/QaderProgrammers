"""Claude login sharing.

The team shares a few Claude subscription accounts. A person who needs to sign
in takes a short hold on one account, asks Claude for a login email, and the
relay (a Google Apps Script in the relay mailbox) posts that email here. The
code or link shows only to the person whose hold it belongs to.

- The page starts hidden from the team (`claude_relay_state.team_visible`):
  until an admin shows it (`PUT /claude/visibility`), only admins can use the
  people endpoints; everyone else gets 404. The machine endpoints and the
  watcher run either way.
- People with the member or lead role see the accounts marked "team"; admins
  see every account. Bots see nothing.
- A hold lasts `claude_hold_minutes`; "More time" stretches it up to
  `claude_hold_max_minutes` in all. Nobody else can hold the account meanwhile.
- The relay is a minute or two behind, so an email may land after the hold
  ended. It still goes to that hold when the hold ended less than
  `claude_late_minutes` ago, nobody held the account since, and the holder did
  not let go. An email older than the current hold never goes to it.
- The holder keeps seeing their emails for `claude_code_minutes` after the hold
  ends, and may still press "I'm signed in" then.
- History says what happened on each hold: signed in, saw the code, code not
  opened, or no code at all.
- An admin's hold is hidden: others see "busy" without a name, and it stays out
  of the history and of "Using this account".
- Each card shows the account's sign-in email (set by admins) to everyone who
  sees the account. The machines it is signed in on (`logins`) go to admins
  only; the team sees "Using this account" instead: people who signed in
  through the hub, each until an estimated login end `claude_member_login_days`
  after the sign-in. Nobody can take themselves off the list, so the team
  always knows who used each account.
- `/claude/ingest` answers `notify_admin`: whether the relay should send the
  email to the admin's Telegram (no hold, an admin's hold, or not a login
  email). A team member's own code stays off it.
- `/claude/ingest` (relay), `/claude/status` (usage job) and `/claude/fleet`
  (the agent fleet push, see app/fleet.py) are signed with `CLAUDE_RELAY_SECRET`
  (HMAC-SHA256 of the raw body) and answer 404 until it is set. Only admins
  read the fleet (GET /claude/fleet).
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import threading
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import delete, select

from app import fleet
from app.config import settings
from app.deps import CurrentUser, DbSession, require_admin, require_human
from app.models import (
    ClaudeAccount,
    ClaudeAudit,
    ClaudeHold,
    ClaudeLoginItem,
    ClaudeRelayState,
    User,
    utcnow,
)

log = logging.getLogger(__name__)

router = APIRouter(prefix="/claude", tags=["claude"])

# parser_miss: an Anthropic email that looks like a login email but the relay
# found no code or link in it (Anthropic changed the format).
KINDS = {"login_code", "login_link", "gmail_forwarding", "notice", "parser_miss"}
LOGIN_KINDS = {"login_code", "login_link"}
# Login and confirmation links the page may show; anything else is dropped.
LINK_HOSTS = {
    "claude.ai",
    "console.anthropic.com",
    "platform.claude.com",
    "mail.google.com",
    "mail-settings.google.com",
}
# An email dated this long before a hold started belongs to someone earlier.
EARLY_SLACK = timedelta(seconds=60)

# Check-then-insert for holds runs in FastAPI's thread pool; one process-wide
# lock keeps two people from both getting the same account (the hub runs a
# single uvicorn worker).
_hold_lock = threading.Lock()


# --- helpers -------------------------------------------------------------------


def _naive_utc(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def _iso(dt: datetime | None) -> str | None:
    return dt.isoformat() + "Z" if dt else None


def _grace() -> timedelta:
    return timedelta(minutes=settings.claude_code_minutes)


def _safe_link(value) -> str | None:
    if not value or not isinstance(value, str):
        return None
    try:
        url = urlparse(value)
    except ValueError:
        return None
    if url.scheme != "https" or (url.hostname or "").lower() not in LINK_HOSTS:
        return None
    return value


def _is_person(user: User) -> bool:
    return user.is_active and not user.is_bot


def _can_see(user: User, account: ClaudeAccount) -> bool:
    if not _is_person(user) or not account.is_active:
        return False
    if user.is_admin:
        return True
    return account.visibility == "team" and (user.is_lead or user.is_member)


def _team_visible(db) -> bool:
    state = db.get(ClaudeRelayState, 1)
    return bool(state and state.team_visible)


def require_shown(user: CurrentUser, db: DbSession) -> None:
    """The people endpoints do not exist for non-admins while the page is hidden."""
    if not user.is_admin and not _team_visible(db):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not found")


def _account_or_404(db, name: str, user: User) -> ClaudeAccount:
    account = db.scalar(select(ClaudeAccount).where(ClaudeAccount.name == name))
    if account is None or not _can_see(user, account):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No such account")
    return account


def _active_hold(db, account_id: int, now: datetime) -> ClaudeHold | None:
    return db.scalar(
        select(ClaudeHold)
        .where(
            ClaudeHold.account_id == account_id,
            ClaudeHold.released_at.is_(None),
            ClaudeHold.ends_at > now,
        )
        .order_by(ClaudeHold.id.desc())
        .limit(1)
    )


def _latest_hold(db, account_id: int) -> ClaudeHold | None:
    return db.scalar(
        select(ClaudeHold).where(ClaudeHold.account_id == account_id).order_by(ClaudeHold.id.desc()).limit(1)
    )


def _my_recent_hold(db, account_id: int, user: User, now: datetime) -> ClaudeHold | None:
    """The caller's hold on this account that is running or ended a moment ago,
    while nobody else has held the account since and the caller did not let go."""
    hold = _latest_hold(db, account_id)
    if hold is None or hold.user_id != user.id or hold.released_at is not None:
        return None
    return hold if now < hold.ends_at + _grace() else None


def _audit(db, user: User, action: str, account_id: int | None, item_id: int | None = None) -> None:
    db.add(ClaudeAudit(user_id=user.id, action=action, account_id=account_id, item_id=item_id))


def _purge(db, now: datetime) -> None:
    cutoff = now - timedelta(hours=settings.claude_item_hours)
    db.execute(delete(ClaudeLoginItem).where(ClaudeLoginItem.created_at < cutoff))


def _verify(body: bytes, signature: str | None) -> dict:
    secret = settings.claude_relay_secret
    if not secret:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not found")
    expected = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    if not signature or not hmac.compare_digest(expected, signature):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Bad signature")
    try:
        payload = json.loads(body or b"{}")
    except json.JSONDecodeError:
        payload = None
    if not isinstance(payload, dict):
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Body must be a JSON object")
    sent = _naive_utc(payload.get("sent_at"))
    age = (utcnow() - sent).total_seconds() if sent else None
    if age is None or age > settings.claude_post_max_age_seconds or age < -120:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Stale or missing sent_at")
    return payload


# --- relay health and alerts ------------------------------------------------------


def _state(db) -> ClaudeRelayState:
    state = db.get(ClaudeRelayState, 1)
    if state is None:
        state = ClaudeRelayState(id=1, alerts=[], team_visible=False)
        db.add(state)
        db.flush()
    return state


def _send_telegram(text: str) -> None:
    token, chat = settings.claude_alert_telegram_token, settings.claude_alert_telegram_chat
    if not token or not chat:
        return

    def run() -> None:
        try:
            body = urllib.parse.urlencode(
                {"chat_id": chat, "text": text, "disable_web_page_preview": "true"}
            ).encode()
            urllib.request.urlopen(
                f"https://api.telegram.org/bot{token}/sendMessage", data=body, timeout=10
            ).read()
        except Exception:  # noqa: BLE001 - an alert must never break the request
            log.warning("claude alert: Telegram send failed")

    threading.Thread(target=run, name="claude-alert", daemon=True).start()


def alert(db, key: str, text: str, cooldown_hours: float = 6) -> bool:
    """Record an alert for admins and send it to Telegram, at most once per
    `key` within `cooldown_hours`. The caller commits."""
    state = _state(db)
    now = utcnow()
    for old in state.alerts or []:
        at = _naive_utc(old.get("at"))
        if old.get("key") == key and at and now - at < timedelta(hours=cooldown_hours):
            return False
    state.alerts = ([{"at": _iso(now), "key": key, "text": text}] + list(state.alerts or []))[:20]
    _send_telegram(f"Claude logins: {text}")
    return True


def relay_silent(state: ClaudeRelayState | None, now: datetime) -> bool:
    if state is None or state.heartbeat_at is None:
        return False
    return now - state.heartbeat_at > timedelta(minutes=settings.claude_relay_silent_minutes)


def watch(db) -> dict:
    """Run by the watcher thread every minute: a silent relay, and accounts
    whose last `claude_no_email_holds` holds, by at least two people, ran out
    with no email and nothing was relayed for the account meanwhile
    (forwarding off or the filter broke)."""
    now = utcnow()
    state = _state(db)
    sent = 0
    if relay_silent(state, now):
        if state.silent_alerted_at is None:
            minutes = int((now - state.heartbeat_at).total_seconds() // 60)
            alert(db, "relay-silent", f"the relay has not checked in for {minutes} minutes; login codes will not "
                  "reach the hub. Check the Apps Script in the relay mailbox (Executions, Triggers).", 0)
            state.silent_alerted_at = now
            sent += 1
    elif state.silent_alerted_at is not None:
        alert(db, "relay-back", "the relay is checking in again.", 0)
        state.silent_alerted_at = None
        sent += 1

    need = max(2, settings.claude_no_email_holds)
    for account in db.scalars(select(ClaudeAccount).where(ClaudeAccount.is_active.is_(True))):
        recent = list(
            db.scalars(
                select(ClaudeHold)
                .where(ClaudeHold.account_id == account.id)
                .order_by(ClaudeHold.id.desc())
                .limit(need)
            )
        )
        if len(recent) < need:
            continue
        # Each ran out on its own (nobody let go or signed in) and no email came.
        empty = all(
            h.released_at is None and h.ends_at <= now and h.code_at is None and h.signed_in_at is None
            for h in recent
        )
        # One person retrying is usually a browser that is already signed in
        # (Claude sends no email then), not broken forwarding.
        people = {h.user_id for h in recent}
        # Any email relayed for this account since the first of these holds
        # proves forwarding works.
        relayed_since = account.last_relayed_at is not None and account.last_relayed_at >= recent[-1].started_at
        if empty and len(people) >= 2 and not relayed_since and alert(
            db,
            f"no-email-{account.name}-{recent[0].id}",
            f"{account.name}: the last {need} holds, by {len(people)} people, got no login email. The owner's Gmail "
            "forwarding or filter may be off, or the relay is not running.",
            24 * 30,
        ):
            sent += 1
    db.commit()
    return {"alerts": sent}


class Watcher:
    """Background thread for `watch`, started and stopped with the app."""

    def __init__(self) -> None:
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> bool:
        if settings.claude_watch == "off":
            return False
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="claude-watch", daemon=True)
        self._thread.start()
        return True

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)

    def _loop(self) -> None:
        from app.database import SessionLocal

        while not self._stop.wait(settings.claude_watch_seconds):
            db = SessionLocal()
            try:
                watch(db)
            except Exception:  # noqa: BLE001 - keep the loop alive
                db.rollback()
                log.exception("claude watch failed")
            finally:
                db.close()


watcher = Watcher()


# --- usage and the suggestion ------------------------------------------------------


def _effective_pct(pct: int | None, resets_at: datetime | None, now: datetime) -> int | None:
    """A limit whose reset time has passed is back to zero."""
    if pct is None:
        return None
    if resets_at is not None and resets_at <= now:
        return 0
    return pct


def _usage_out(account: ClaudeAccount, now: datetime) -> dict:
    stale = account.status_at is None or now - account.status_at > timedelta(hours=settings.claude_usage_stale_hours)
    return {
        "session_pct": _effective_pct(account.session_pct, account.session_resets_at, now),
        "session_resets_at": _iso(account.session_resets_at),
        "weekly_pct": _effective_pct(account.weekly_pct, account.weekly_resets_at, now),
        "weekly_resets_at": _iso(account.weekly_resets_at),
        "fable_pct": _effective_pct(account.fable_pct, account.fable_resets_at, now),
        "fable_resets_at": _iso(account.fable_resets_at),
        "updated_at": _iso(account.status_at),
        "stale": stale,
    }


def _suggest(cards: list[dict]) -> str | None:
    """The free account with the most room: weekly matters most (the fuller of
    the all-models week and the Fable week), then the session; unknown or
    stale numbers count as fairly full. An unknown Fable week leaves the
    all-models week alone."""
    best, best_score = None, None
    for card in cards:
        if card["hold"]["state"] == "busy":
            continue
        u = card["usage"]
        weekly = u["weekly_pct"] if u["weekly_pct"] is not None else 60
        if u.get("fable_pct") is not None:
            weekly = max(weekly, u["fable_pct"])
        session = u["session_pct"] if u["session_pct"] is not None else 50
        if weekly >= 90 or session >= 90:
            continue
        score = weekly + 0.5 * session + (20 if u["stale"] else 0)
        if best_score is None or score < best_score:
            best, best_score = card["name"], score
    return best


def _outcome(hold: ClaudeHold) -> str:
    if hold.signed_in_at:
        return "signed_in"
    if hold.revealed_at:
        return "opened"
    if hold.code_at:
        return "code_unopened"
    return "no_code"


def _items_out(items: list[ClaudeLoginItem], now: datetime) -> list[dict]:
    """Newest first. A login email older than a newer one on the same hold is
    marked replaced: Claude usually cancels the earlier code."""
    out = []
    newest_login_seen: set[int | None] = set()
    for item in items:
        fresh = now - item.received_at < _grace()
        replaced = False
        if item.kind in LOGIN_KINDS:
            replaced = item.hold_id in newest_login_seen
            newest_login_seen.add(item.hold_id)
        out.append(
            {
                "id": item.id,
                "kind": item.kind,
                "subject": item.subject,
                "received_at": _iso(item.received_at),
                "expired": not fresh,
                "replaced": replaced,
                "has_code": bool(item.code),
                "has_link": bool(item.link),
            }
        )
    return out


def _using_out(db, account: ClaudeAccount, user: User, now: datetime) -> list[dict]:
    """People signed in to this account through the hub, newest first: one entry
    per person (their latest sign-in), until the estimated login end passes.
    Admins' hidden holds show to admins only."""
    days = timedelta(days=settings.claude_member_login_days)
    q = select(ClaudeHold).where(
        ClaudeHold.account_id == account.id,
        ClaudeHold.signed_in_at.is_not(None),
        ClaudeHold.signed_in_at > now - days,
    )
    if not user.is_admin:
        q = q.where(ClaudeHold.hidden.is_(False))
    seen: set[int] = set()
    out = []
    for h in db.scalars(q.order_by(ClaudeHold.signed_in_at.desc(), ClaudeHold.id.desc())):
        if h.user_id in seen:
            continue
        # A newer sign-in by the same person replaces the older one.
        seen.add(h.user_id)
        out.append(
            {
                "by": h.user.name,
                "mine": h.user_id == user.id,
                "hidden": h.hidden,
                "signed_in_at": _iso(h.signed_in_at),
                "ends_about": _iso(h.signed_in_at + days),
            }
        )
    return out


def _account_out(db, account: ClaudeAccount, user: User, now: datetime) -> dict:
    hold = _active_hold(db, account.id, now)
    if hold is None:
        state = {"state": "free"}
    elif hold.user_id == user.id:
        state = {
            "state": "mine",
            "hold_id": hold.id,
            "ends_at": _iso(hold.ends_at),
            "max_ends_at": _iso(hold.started_at + timedelta(minutes=settings.claude_hold_max_minutes)),
        }
    else:
        show_name = user.is_admin or not hold.hidden
        state = {
            "state": "busy",
            "by": hold.user.name if show_name else None,
            "ends_at": _iso(hold.ends_at),
        }

    # Emails: admins see every one; a person sees those of their own running or
    # just-ended hold.
    items: list[ClaudeLoginItem] = []
    last_hold = None
    q = select(ClaudeLoginItem).where(ClaudeLoginItem.account_id == account.id)
    if user.is_admin:
        items = list(db.scalars(q.order_by(ClaudeLoginItem.id.desc()).limit(5)))
    else:
        mine = _my_recent_hold(db, account.id, user, now)
        if mine is not None:
            items = list(db.scalars(q.where(ClaudeLoginItem.hold_id == mine.id).order_by(ClaudeLoginItem.id.desc())))
            if state["state"] != "mine":
                last_hold = {
                    "ended_at": _iso(mine.ends_at),
                    "visible_until": _iso(mine.ends_at + _grace()),
                    "signed_in": bool(mine.signed_in_at),
                }

    hq = select(ClaudeHold).where(ClaudeHold.account_id == account.id)
    if not user.is_admin:
        hq = hq.where(ClaudeHold.hidden.is_(False))
    recent = [
        {
            "by": h.user.name,
            "started_at": _iso(h.started_at),
            "running": h.released_at is None and h.ends_at > now,
            "outcome": _outcome(h),
            "code_opened": bool(h.revealed_at),
            "hidden": h.hidden,
        }
        for h in db.scalars(hq.order_by(ClaudeHold.id.desc()).limit(5))
    ]

    usage = _usage_out(account, now)
    near = [
        p for p in (usage["session_pct"], usage["weekly_pct"], usage["fable_pct"]) if p is not None and p >= 80
    ]
    out = {
        "name": account.name,
        "label": account.label,
        "email": account.email,
        "visibility": account.visibility,
        "usage": usage,
        "near_limit": bool(near),
        "last_relayed_at": _iso(account.last_relayed_at) if user.is_admin else None,
        "using": _using_out(db, account, user, now),
        "hold": state,
        "last_hold": last_hold,
        "items": _items_out(items, now),
        "recent": recent,
    }
    # The machines it is signed in on: admins only.
    if user.is_admin:
        out["logins"] = account.logins or []
    return out


# --- people --------------------------------------------------------------------


@router.get("/accounts", dependencies=[Depends(require_shown)])
def list_accounts(user: CurrentUser, db: DbSession) -> dict:
    now = utcnow()
    accounts = db.scalars(select(ClaudeAccount).order_by(ClaudeAccount.sort, ClaudeAccount.name))
    out = [_account_out(db, a, user, now) for a in accounts if _can_see(user, a)]
    state = db.get(ClaudeRelayState, 1)
    result: dict = {
        "accounts": out,
        "suggested": _suggest(out),
        "hold_minutes": settings.claude_hold_minutes,
        "code_minutes": settings.claude_code_minutes,
        # Everyone sees when the relay is down: codes will not arrive.
        "relay": {
            "seen_at": _iso(state.heartbeat_at) if state else None,
            "silent": relay_silent(state, now),
        },
    }
    if user.is_admin and _is_person(user):
        result["alerts"] = (state.alerts or [])[:10] if state else []
        result["team_visible"] = bool(state and state.team_visible)
        # Gmail forwarding requests and emails for no known account.
        loose = list(
            db.scalars(
                select(ClaudeLoginItem)
                .where(ClaudeLoginItem.account_id.is_(None))
                .order_by(ClaudeLoginItem.id.desc())
                .limit(10)
            )
        )
        by_id = {i.id: i for i in loose}
        result["unassigned"] = [{**x, "requester": by_id[x["id"]].requester} for x in _items_out(loose, now)]
    return result


@router.post("/accounts/{name}/hold", dependencies=[Depends(require_human), Depends(require_shown)])
def hold_account(name: str, user: CurrentUser, db: DbSession) -> dict:
    account = _account_or_404(db, name, user)
    with _hold_lock:
        now = utcnow()
        current = _active_hold(db, account.id, now)
        if current is not None and current.user_id != user.id:
            who = current.user.name if (user.is_admin or not current.hidden) else None
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "message": f"{who} is using {account.name}" if who else f"{account.name} is busy",
                    "by": who,
                    "ends_at": _iso(current.ends_at),
                },
            )
        # One hold per person: taking a new account lets go of the old one.
        for other in db.scalars(
            select(ClaudeHold).where(
                ClaudeHold.user_id == user.id,
                ClaudeHold.released_at.is_(None),
                ClaudeHold.ends_at > now,
                ClaudeHold.account_id != account.id,
            )
        ):
            other.released_at = now
            _audit(db, user, "release", other.account_id)
        if current is not None:
            limit = current.started_at + timedelta(minutes=settings.claude_hold_max_minutes)
            ends = min(now + timedelta(minutes=settings.claude_hold_minutes), limit)
            if ends <= current.ends_at:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail={
                        "message": f"A hold lasts at most {settings.claude_hold_max_minutes} minutes. "
                        "Let go and take it again if nobody is waiting.",
                        "by": None,
                        "ends_at": _iso(current.ends_at),
                    },
                )
            current.ends_at = ends
            _audit(db, user, "extend", account.id)
        else:
            db.add(
                ClaudeHold(
                    account_id=account.id,
                    user_id=user.id,
                    started_at=now,
                    ends_at=now + timedelta(minutes=settings.claude_hold_minutes),
                    hidden=user.is_admin,
                )
            )
            _audit(db, user, "hold", account.id)
        db.commit()
    return _account_out(db, account, user, utcnow())


@router.post("/accounts/{name}/release", dependencies=[Depends(require_human), Depends(require_shown)])
def release_account(name: str, user: CurrentUser, db: DbSession) -> dict:
    account = _account_or_404(db, name, user)
    now = utcnow()
    current = _active_hold(db, account.id, now)
    if current is not None and (current.user_id == user.id or user.is_admin):
        current.released_at = now
        _audit(db, user, "release", account.id)
        db.commit()
    return _account_out(db, account, user, utcnow())


@router.post("/accounts/{name}/signed-in", dependencies=[Depends(require_human), Depends(require_shown)])
def signed_in(name: str, user: CurrentUser, db: DbSession) -> dict:
    """Works on the caller's running hold, or on the one that just ended if
    nobody has held the account since."""
    account = _account_or_404(db, name, user)
    now = utcnow()
    hold = _my_recent_hold(db, account.id, user, now)
    if hold is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="You have no running or just-ended hold on this account",
        )
    hold.signed_in_at = now
    if hold.released_at is None:
        hold.released_at = min(now, hold.ends_at)
    _audit(db, user, "signed_in", account.id)
    db.commit()
    return _account_out(db, account, user, utcnow())


@router.post("/items/{item_id}/reveal", dependencies=[Depends(require_human), Depends(require_shown)])
def reveal(item_id: int, user: CurrentUser, db: DbSession) -> dict:
    item = db.get(ClaudeLoginItem, item_id)
    if item is None or not _is_person(user):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No such email")
    hold = db.get(ClaudeHold, item.hold_id) if item.hold_id is not None else None
    allowed = user.is_admin
    if not allowed and hold is not None and hold.user_id == user.id:
        mine = _my_recent_hold(db, hold.account_id, user, utcnow())
        allowed = mine is not None and mine.id == hold.id
    if not allowed:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No such email")
    if hold is not None and hold.user_id == user.id and hold.revealed_at is None:
        hold.revealed_at = utcnow()
    _audit(db, user, "reveal", item.account_id, item.id)
    db.commit()
    return {"id": item.id, "kind": item.kind, "code": item.code, "link": item.link}


# --- admins --------------------------------------------------------------------


class AccountIn(BaseModel):
    label: str | None = Field(default=None, max_length=120)
    # Left out: the stored email stays. Empty or null clears it.
    email: str | None = Field(default=None, max_length=255)
    visibility: str = Field(default="admin", pattern="^(team|admin)$")
    sort: int = 0
    is_active: bool = True


@router.put("/accounts/{name}", dependencies=[Depends(require_human)])
def upsert_account(name: str, body: AccountIn, db: DbSession, admin: User = Depends(require_admin)) -> dict:
    if not name or len(name) > 20 or not name.replace("-", "").replace("_", "").isalnum():
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Bad account name")
    account = db.scalar(select(ClaudeAccount).where(ClaudeAccount.name == name))
    if account is None:
        account = ClaudeAccount(name=name, logins=[])
        db.add(account)
    account.label = body.label
    if "email" in body.model_fields_set:
        email = (body.email or "").strip()
        if email and ("@" not in email or " " in email):
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Bad email")
        account.email = email or None
    account.visibility = body.visibility
    account.sort = body.sort
    account.is_active = body.is_active
    db.commit()
    return {
        "name": account.name,
        "label": account.label,
        "email": account.email,
        "visibility": account.visibility,
        "sort": account.sort,
        "is_active": account.is_active,
    }


class VisibilityIn(BaseModel):
    visible: bool


@router.get("/visibility")
def get_visibility(user: CurrentUser, db: DbSession) -> dict:
    """Whether the team may use the page; the web app shows the nav link by it."""
    return {"visible": _team_visible(db)}


@router.put("/visibility", dependencies=[Depends(require_human)])
def set_visibility(body: VisibilityIn, db: DbSession, admin: User = Depends(require_admin)) -> dict:
    state = _state(db)
    if state.team_visible != body.visible:
        state.team_visible = body.visible
        _audit(db, admin, "show" if body.visible else "hide", None)
    db.commit()
    return {"visible": state.team_visible}


@router.get("/audit")
def audit(db: DbSession, admin: User = Depends(require_admin), limit: int = 100) -> list[dict]:
    rows = db.execute(
        select(ClaudeAudit, ClaudeAccount.name, User.name)
        .join(User, User.id == ClaudeAudit.user_id)
        .outerjoin(ClaudeAccount, ClaudeAccount.id == ClaudeAudit.account_id)
        .order_by(ClaudeAudit.id.desc())
        .limit(max(1, min(limit, 500)))
    )
    return [
        {"at": _iso(a.at), "action": a.action, "account": acc, "by": who, "item_id": a.item_id}
        for a, acc, who in rows
    ]


# --- machines (signed) -----------------------------------------------------------


def _hold_for_email(db, account: ClaudeAccount, received_at: datetime, now: datetime) -> ClaudeHold | None:
    """The hold a login email belongs to, or None (admins only)."""
    hold = _active_hold(db, account.id, now)
    if hold is not None:
        # Dated before this hold began: someone earlier asked for it.
        return hold if received_at >= hold.started_at - EARLY_SLACK else None
    # Late email: the latest hold, if nobody held the account since and it
    # ended a moment ago on its own, or its holder pressed "I'm signed in" a
    # moment ago (the relay runs up to a minute or two behind, so people often
    # finish before their email reaches the hub). A hold the person let go of
    # does not get it.
    hold = _latest_hold(db, account.id)
    if hold is None or received_at < hold.started_at - EARLY_SLACK:
        return None
    late = timedelta(minutes=settings.claude_late_minutes)
    ran_out = hold.released_at is None and hold.signed_in_at is None and now - hold.ends_at <= late
    just_signed_in = hold.signed_in_at is not None and now - hold.signed_in_at <= late
    return hold if ran_out or just_signed_in else None


@router.post("/ingest", status_code=status.HTTP_201_CREATED)
async def ingest(
    request: Request, db: DbSession, x_relay_signature: str | None = Header(default=None)
) -> dict:
    payload = _verify(await request.body(), x_relay_signature)
    message_id = str(payload.get("message_id") or "")[:255]
    kind = payload.get("kind")
    if not message_id or kind not in KINDS:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="message_id and kind needed")
    if db.scalar(select(ClaudeLoginItem.id).where(ClaudeLoginItem.message_id == message_id)):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Already received")

    now = utcnow()
    received_at = _naive_utc(payload.get("received_at")) or now
    account = None
    if payload.get("account") and kind != "gmail_forwarding":
        account = db.scalar(select(ClaudeAccount).where(ClaudeAccount.name == str(payload["account"])))
    hold = _hold_for_email(db, account, received_at, now) if account is not None else None
    if hold is not None:
        if hold.code_at is None:
            hold.code_at = now
        # Give the holder time to use what just arrived.
        if hold.released_at is None and hold.ends_at > now:
            hold.ends_at = max(hold.ends_at, now + timedelta(minutes=settings.claude_extend_on_code_minutes))
    item = ClaudeLoginItem(
        message_id=message_id,
        account_id=account.id if account is not None else None,
        kind=kind,
        code=(str(payload.get("code"))[:20] if payload.get("code") else None),
        link=_safe_link(payload.get("link")),
        subject=(str(payload.get("subject") or ""))[:255] or None,
        requester=(str(payload.get("requester") or ""))[:255] or None,
        received_at=received_at,
        hold_id=hold.id if hold is not None else None,
    )
    db.add(item)
    state = _state(db)
    state.heartbeat_at = now
    if account is not None:
        account.last_relayed_at = now
    name = account.name if account is not None else (payload.get("account") or "unknown account")
    if kind == "parser_miss":
        alert(db, f"parser-miss-{message_id}", f"{name}: an Anthropic email looked like a login email but the relay "
              f"found no code or link (subject: {item.subject or '-'}). The email format may have changed.", 24)
    elif kind in LOGIN_KINDS and account is not None and hold is None:
        alert(db, f"no-hold-{message_id}", f"{name}: a login email arrived with no hold on the hub. Someone may be "
              "signing in outside the hub (or it was you).", 24)
    # The relay sends the email to the admin's Telegram only when the hub says
    # so: a team member's own code goes to them alone.
    notify_admin = kind not in LOGIN_KINDS or hold is None or hold.hidden or hold.user.is_admin
    _purge(db, now)
    db.commit()
    return {"ok": True, "id": item.id, "to_holder": hold is not None, "notify_admin": bool(notify_admin)}


@router.post("/heartbeat")
async def heartbeat(
    request: Request, db: DbSession, x_relay_signature: str | None = Header(default=None)
) -> dict:
    """The relay checks in every few minutes, email or not."""
    _verify(await request.body(), x_relay_signature)
    _state(db).heartbeat_at = utcnow()
    db.commit()
    return {"ok": True}


@router.post("/status")
async def push_status(
    request: Request, db: DbSession, x_relay_signature: str | None = Header(default=None)
) -> dict:
    payload = _verify(await request.body(), x_relay_signature)
    accounts = payload.get("accounts") or {}
    if not isinstance(accounts, dict):
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="accounts must be an object")
    now = utcnow()
    updated = []

    def pct(v):
        return int(round(float(v))) if isinstance(v, (int, float)) else None

    for name, data in accounts.items():
        account = db.scalar(select(ClaudeAccount).where(ClaudeAccount.name == str(name)))
        if account is None or not isinstance(data, dict):
            continue
        if "session_pct" in data:
            account.session_pct = pct(data.get("session_pct"))
            account.session_resets_at = _naive_utc(data.get("session_resets_at"))
        if "weekly_pct" in data:
            account.weekly_pct = pct(data.get("weekly_pct"))
            account.weekly_resets_at = _naive_utc(data.get("weekly_resets_at"))
        if "fable_pct" in data:
            account.fable_pct = pct(data.get("fable_pct"))
            account.fable_resets_at = _naive_utc(data.get("fable_resets_at"))
        if isinstance(data.get("logins"), list):
            account.logins = [
                {
                    "host": str(x.get("host", ""))[:40],
                    "ends_at": x.get("ends_at"),
                    "level": str(x.get("level", ""))[:20],
                }
                for x in data["logins"][:12]
                if isinstance(x, dict)
            ]
        account.status_at = now
        updated.append(account.name)
    db.commit()
    return {"ok": True, "updated": updated}


# --- the agent fleet (signed push, admin read) -----------------------------------


@router.post("/fleet")
async def push_fleet(
    request: Request, db: DbSession, x_relay_signature: str | None = Header(default=None)
) -> dict:
    """The coding server's fleet push: the run mode and the registered seats,
    signed like /claude/status. The newest push is the live view; a day of
    pushes is kept."""
    payload = _verify(await request.body(), x_relay_signature)
    try:
        row = fleet.store(db, payload)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from None
    db.commit()
    return {"ok": True, "id": row.id, "seats": len(row.seats), "unregistered": row.unregistered}


@router.get("/fleet")
def read_fleet(
    db: DbSession,
    admin: User = Depends(require_admin),
    history_hours: int = Query(default=24, ge=0, le=24, description="0 leaves the history out"),
) -> dict:
    """Admins only: the run mode and every seat from the newest push, whether
    it is stale, and one line per push over the last `history_hours`."""
    if not _is_person(admin):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="This action requires role: admin")
    row = fleet.latest(db)
    return {
        "latest": fleet.snapshot_out(row),
        "stale": fleet.is_stale(row),
        "stale_minutes": settings.claude_fleet_stale_minutes,
        "history": fleet.history(db, history_hours) if history_hours else [],
    }
