"""The review bot: rules for a bot account with `can_review`.

A review bot checks agent work so that a person does not have to close every
task by hand. It is deliberately narrow:

- it approves (in_review to done) or sends back (in_review to in_progress, then
  to the task's queue) only a task whose last hand-back came from another bot,
  under an agent name that differs from the caller's, so no agent approves its
  own work, and only when that hand-back belongs to the current round (its
  author moved the task to review, after its own last claim and after the task
  last left review; never after a lead's reopen);
- only on the task sides its token lists (`ApiToken.review_sides`);
- never on a restricted task, a Lead-assigns task, or a task a person owns (a
  person is an assignee, or a person wrote the last hand-back);
- it adds and removes queue tags only (`settings.review_tags`), within the
  same side, restricted, Lead-assigns and person limits, and never on a task in
  backlog or needs_confirm (planning and decisions stay with a lead);
- it does nothing else: no drop, triage, import, assign, brief edit,
  restricted or Lead-assigns switch, criterion marking, claim or proposal.

Each function returns why the act is refused, or None when it is allowed. The
routes turn a reason into 403, and a wrong status into 409.
"""

from __future__ import annotations

import re
from fnmatch import fnmatchcase
from typing import TYPE_CHECKING

from app.config import settings
from app.models import CLOSED_STATUSES, Comment, CommentKind, EventType, Task, TaskStatus, User

if TYPE_CHECKING:  # pragma: no cover
    from app.deps import Auth

# An agent named like `cs-agent-b` gets its send-backs in queue `cs-queue-b`.
AGENT_QUEUE_RE = re.compile(r"^(?P<prefix>[a-z0-9]+)-agent-(?P<letter>[a-z0-9]+)$")
# A lead may reopen a done task for this long after it closed.
REOPEN_DAYS = 7


def review_tag_patterns() -> list[str]:
    return [p.strip() for p in settings.review_tags.split(",") if p.strip()]


def is_review_tag(tag: str) -> bool:
    return any(fnmatchcase(tag, pattern) for pattern in review_tag_patterns())


def queue_tag_for(agent_name: str | None) -> str | None:
    """The queue tag that routes work back to an agent, when its name says one."""
    match = AGENT_QUEUE_RE.match(agent_name or "")
    if match is None:
        return None
    tag = f"{match['prefix']}-queue-{match['letter']}"
    return tag if is_review_tag(tag) else None


def last_handback(task: Task) -> Comment | None:
    handbacks = [c for c in task.comments if c.kind is CommentKind.handback]
    return max(handbacks, key=lambda c: c.id) if handbacks else None


def _people_assigned(task: Task) -> list[User]:
    return [u for u in (task.assignee_1, task.assignee_2) if u is not None and not u.is_bot]


def _scope_block(task: Task, auth: "Auth") -> str | None:
    """Limits shared by every review-bot write: agent, side, restricted, Lead-assigns, people."""
    if not auth.agent:
        return "A review token must act as one named agent"
    if task.restricted:
        return "A review bot never acts on restricted work"
    if task.assign_only:
        return "A review bot never acts on a Lead-assigns task"
    sides = (auth.token.review_sides if auth.token is not None else None) or []
    if task.side is None or task.side.value not in sides:
        side = task.side.value if task.side is not None else "no side"
        listed = ", ".join(sides) or "none"
        return f"This review token acts on sides {listed}; the task is {side}"
    people = _people_assigned(task)
    if people:
        who = ", ".join(f"@{u.handle or u.name}" for u in people)
        return f"A person owns this task ({who}); a lead reviews it"
    return None


def review_block(task: Task, auth: "Auth") -> str | None:
    """Why this review bot may not approve or send back `task`; None when it may."""
    reason = _scope_block(task, auth)
    if reason:
        return reason
    last = last_handback(task)
    if last is None:
        return "No hand-back on this task; a lead reviews it"
    author = last.author
    if author is None or not author.is_bot:
        return "A person wrote the last hand-back; a lead reviews it"
    if author.id == auth.user.id:
        return "This review bot wrote the last hand-back itself"
    if not last.agent_name:
        return "The last hand-back names no agent; a lead reviews it"
    if last.agent_name == auth.agent:
        return f"Agent {auth.agent} wrote the last hand-back; another agent or a lead reviews it"
    return _handback_is_current(task, last, auth)


def _handback_is_current(task: Task, last: Comment, auth: "Auth") -> str | None:
    """The hand-back must belong to this round of review: the author moved the
    task to review, and posted it after its own last claim and after the task
    last left review. Otherwise an old bot hand-back could open a person's work
    (a person moves a task to review without one) or a lead's reopen."""
    events = sorted(task.events, key=lambda e: e.id or 0)
    entries = [e for e in events if e.to_status is TaskStatus.in_review]
    if not entries:
        return "Nobody moved this task to review; a lead reviews it"
    entry = entries[-1]
    if entry.event_type is EventType.reopened:
        return "A lead reopened this task; a lead reviews it"
    if entry.actor_id != last.author_id:
        return "Someone other than the hand-back's author moved it to review; a lead reviews it"
    if entry.agent_name and entry.agent_name == auth.agent:
        return f"Agent {auth.agent} moved it to review; another agent or a lead reviews it"
    since = [e.timestamp for e in events if (e.id or 0) < (entry.id or 0) and (
        e.from_status is TaskStatus.in_review
        or (e.event_type is EventType.claimed and e.actor_id == last.author_id))]
    if since and last.created_at < max(since):
        return "The last hand-back is older than this round of work; a lead reviews it"
    return None


def tag_block(task: Task, auth: "Auth", old: list[str], new: list[str]) -> str | None:
    """Why this review bot may not change the tags from `old` to `new`; None when it may."""
    changed = sorted(set(old) ^ set(new))
    other = [t for t in changed if not is_review_tag(t)]
    if other:
        allowed = ", ".join(review_tag_patterns()) or "none"
        return f"A review bot changes only queue tags ({allowed}); not: {', '.join(other)}"
    reason = _scope_block(task, auth)
    if reason:
        return reason
    if task.status in (TaskStatus.backlog, TaskStatus.needs_confirm):
        return f"A review bot routes only planned or active work; the task is {task.status.value}"
    if task.claimed_by is not None and task.claimer is not None and not task.claimer.is_bot:
        return "A person holds this task; a lead routes it"
    return None


def reviewed(task: Task, bot: User) -> bool:
    """Did this bot approve or send back the task? It may then comment on it."""
    return any(e.actor_id == bot.id and e.event_type in (EventType.approved, EventType.rejected)
               for e in task.events)


def strip_queue_tags(tags: list[str], keep: str | None = None) -> list[str]:
    """`tags` without review tags, plus `keep` when given."""
    out = [t for t in tags if not is_review_tag(t)]
    if keep:
        out.append(keep)
    return out


def can_reopen(task: Task, now) -> str | None:
    """Why a lead may not reopen `task`; None when it may."""
    if task.status is not TaskStatus.done:
        return f"Only a done task can be reopened (task is '{task.status.value}')"
    closes = [e.timestamp for e in task.events
              if e.to_status is TaskStatus.done and e.event_type in (EventType.closed, EventType.approved,
                                                                     EventType.status_changed)]
    if not closes:
        return "No close event on this task"
    days = (now - max(closes)).total_seconds() / 86400
    if days > REOPEN_DAYS:
        return f"Closed {days:.0f} days ago; a reopen works within {REOPEN_DAYS} days. File a follow-up task"
    if task.parent is not None and task.parent.status in CLOSED_STATUSES:
        return f"Its parent HUB-{task.parent.id} is closed; file a follow-up task"
    return None
