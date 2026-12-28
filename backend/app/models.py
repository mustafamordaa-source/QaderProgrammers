"""ORM models: users, tasks, the append-only task_events audit log, and the
agent-hub tables (comments, acceptance criteria, git links, API tokens)."""

from __future__ import annotations

import enum
from datetime import date, datetime, timezone

from sqlalchemy import (
    DDL,
    JSON,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    event,
)
from sqlalchemy import and_, or_
from sqlalchemy.ext.hybrid import hybrid_property
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


def utcnow() -> datetime:
    """Naive UTC timestamp. Everything in the DB is UTC; the client localises."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


class Role(str, enum.Enum):
    leader = "leader"
    # Shown as "Member" in the UI. The stored value stays "programmer" so
    # existing rows need no data migration.
    programmer = "programmer"
    # Read-only account, for example for a manager who follows the board.
    viewer = "viewer"


class AccessRole(str, enum.Enum):
    """What a person may do. A person holds one or more; rights add up.

    - admin: people, bot accounts, everyone's tokens, settings; also every
      lead right
    - lead: runs the work: triage, assign, approve, reject, drop, restricted
    - member: does the work: can be assigned, claims, moves own tasks
    - viewer: reads; ignored when combined with any other role
    """

    admin = "admin"
    lead = "lead"
    member = "member"
    viewer = "viewer"


ACCESS_ORDER: tuple[AccessRole, ...] = (
    AccessRole.admin,
    AccessRole.lead,
    AccessRole.member,
    AccessRole.viewer,
)


def normalise_roles(values) -> list[str]:
    """Deduplicate, order, and drop viewer when anything stronger is present."""
    wanted = {AccessRole(v).value if not isinstance(v, AccessRole) else v.value for v in values or []}
    if wanted - {AccessRole.viewer.value}:
        wanted.discard(AccessRole.viewer.value)
    return [r.value for r in ACCESS_ORDER if r.value in wanted]


def legacy_role_for(roles: list[str]) -> "Role":
    """The single role stored in the old `role` column, for older clients."""
    if AccessRole.admin.value in roles or AccessRole.lead.value in roles:
        return Role.leader
    if AccessRole.member.value in roles:
        return Role.programmer
    return Role.viewer


class AccountType(str, enum.Enum):
    person = "person"
    # A service account for an automated agent (for example a server-side
    # scanner). No password login; an admin issues its tokens; it can only
    # propose tasks.
    bot = "bot"


class Side(str, enum.Enum):
    """Which part of the work a task (or a person) covers."""

    fe = "fe"
    be = "be"
    mobile = "mobile"
    content = "content"
    infra = "infra"
    qa = "qa"
    design = "design"
    other = "other"


class ActorKind(str, enum.Enum):
    """Who made a change. The server sets it from the auth type, never from the
    request body: a browser login is a human, an API token is an agent, a
    webhook or timer is the system."""

    human = "human"
    agent = "agent"
    system = "system"


class Priority(str, enum.Enum):
    low = "low"
    medium = "medium"
    high = "high"
    urgent = "urgent"


# Difficulty is estimated on a Fibonacci scale. The widening gaps are the point:
# they remove the argument over whether something is a 6 or a 7, and force a
# genuinely large task into a bucket of its own instead of being squashed into
# the top of a linear scale. Distinct from `priority`, which is urgency.
POINT_VALUES: tuple[int, ...] = (1, 2, 3, 5, 8, 13)
DEFAULT_POINTS = 3


class TaskKind(str, enum.Enum):
    """What sort of work a task is. Each kind has a template (see templates.py)."""

    task = "task"
    bug = "bug"
    feature = "feature"
    chore = "chore"
    content = "content"
    docs = "docs"
    research = "research"


class LinkKind(str, enum.Enum):
    # from_task blocks to_task: to_task cannot be claimed while from_task is open.
    blocks = "blocks"
    relates = "relates"
    # from_task duplicates to_task (the one to keep).
    duplicates = "duplicates"


class TaskStatus(str, enum.Enum):
    # Filed by a machine (or a member's agent) and waiting for the leader.
    proposed = "proposed"
    backlog = "backlog"
    to_do = "to_do"
    in_progress = "in_progress"
    in_review = "in_review"
    blocked = "blocked"
    needs_confirm = "needs_confirm"
    done = "done"
    dropped = "dropped"
    # Legacy values. Old event rows carry them and the event log is
    # append-only, so they stay readable. No transition can enter them; the
    # 0002 migration moved every live task to `in_progress` plus `side`.
    in_progress_front = "in_progress_front"
    in_progress_back = "in_progress_back"


LEGACY_IN_PROGRESS: frozenset[TaskStatus] = frozenset(
    {TaskStatus.in_progress_front, TaskStatus.in_progress_back}
)
CLOSED_STATUSES: frozenset[TaskStatus] = frozenset({TaskStatus.done, TaskStatus.dropped})


def normalise_status(value: TaskStatus) -> TaskStatus:
    """Fold the legacy in-progress values into `in_progress`."""
    return TaskStatus.in_progress if value in LEGACY_IN_PROGRESS else value


class DeployState(str, enum.Enum):
    none = "none"
    staging = "staging"
    production = "production"


class CommentKind(str, enum.Enum):
    note = "note"
    question = "question"
    answer = "answer"
    decision = "decision"
    review = "review"
    handback = "handback"


class CriterionState(str, enum.Enum):
    open = "open"
    met = "met"
    dropped = "dropped"


class GitLinkKind(str, enum.Enum):
    branch = "branch"
    pr = "pr"
    commit = "commit"


class EventType(str, enum.Enum):
    created = "created"
    status_changed = "status_changed"
    rejected = "rejected"
    approved = "approved"
    closed = "closed"
    # Agent-hub events. The KPI layer reads only the five above.
    claimed = "claimed"
    released = "released"
    assigned = "assigned"
    field_changed = "field_changed"
    commented = "commented"
    question_asked = "question_asked"
    question_answered = "question_answered"
    criterion_added = "criterion_added"
    criterion_changed = "criterion_changed"
    git_linked = "git_linked"
    deployed = "deployed"
    dropped = "dropped"
    linked = "linked"
    unlinked = "unlinked"
    seen_again = "seen_again"
    triaged = "triaged"
    doc_saved = "doc_saved"
    file_added = "file_added"
    file_removed = "file_removed"
    context_added = "context_added"
    context_removed = "context_removed"
    # A lead took a done task back to review (POST /tasks/{id}/reopen).
    reopened = "reopened"


# Store enums as their string values rather than the Python member names, so the
# SQLite rows stay readable and match the API payloads exactly.
def _str_enum(enum_cls: type[enum.Enum], name: str) -> Enum:
    return Enum(enum_cls, name=name, values_callable=lambda e: [m.value for m in e])


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    email: Mapped[str] = mapped_column(String(255), unique=True, nullable=False, index=True)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    role: Mapped[Role] = mapped_column(_str_enum(Role, "role"), nullable=False)
    # Accounts are deactivated, never deleted: tasks and every row in the
    # append-only event log reference users, so removing one would either fail
    # on the foreign key or destroy the history the KPIs are computed from.
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)

    # Short name for questions and the CLI (`--to sara`). Unique when set.
    handle: Mapped[str | None] = mapped_column(String(40), nullable=True, unique=True)
    github_login: Mapped[str | None] = mapped_column(String(80), nullable=True)
    # Which sides this person works on, for example ["fe", "content"].
    sides: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    # In-progress tasks before a claim warns. Warn-only for now.
    wip_limit: Mapped[int] = mapped_column(Integer, default=2, nullable=False)
    # Access roles (see AccessRole). `role` above is kept in step for older
    # clients; new code reads these properties.
    roles: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    account_type: Mapped[AccountType] = mapped_column(
        _str_enum(AccountType, "account_type"), default=AccountType.person, nullable=False
    )
    # A bot an admin lets work tasks like a member (assigned, claims, parts,
    # hand-backs). Only meaningful on bot accounts; false for people.
    can_work: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    # A bot an admin lets review agent work: approve or send back a task in
    # review whose last hand-back came from another bot agent, and set queue
    # tags (see app/review.py). Never together with can_work.
    can_review: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0", nullable=False)
    # Notifications: email on or off, which kinds, and an optional address
    # other than the login email.
    email_notifications: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    notify_kinds: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    notify_address: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # False until this person saves their email kinds on a form that offers the
    # message kinds. Until then those count as on, whatever older list is saved.
    message_email_chosen: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0", nullable=False)
    # May read platform logs (members, leads, working bots). On by default; a
    # lead or admin can switch it off for one account.
    logs_access: Mapped[bool] = mapped_column(Boolean, default=True, server_default="1", nullable=False)

    # Not a column. `get_auth` sets it on every request: the agent name fixed on
    # the API token in use (see ApiToken.agent_name), or None. Claims, `mine`,
    # notifications and the lock column then compare user plus agent.
    bound_agent = None

    @property
    def effective_roles(self) -> list[str]:
        if self.roles:
            return normalise_roles(self.roles)
        # Rows written before roles existed.
        return {
            Role.leader: [AccessRole.admin.value, AccessRole.lead.value],
            Role.programmer: [AccessRole.member.value],
            Role.viewer: [AccessRole.viewer.value],
        }[self.role]

    def set_roles(self, values) -> None:
        roles = normalise_roles(values)
        if not roles:
            raise ValueError("a person needs at least one role")
        self.roles = roles
        self.role = legacy_role_for(roles)

    @property
    def is_admin(self) -> bool:
        return AccessRole.admin.value in self.effective_roles

    @property
    def is_lead(self) -> bool:
        roles = self.effective_roles
        return AccessRole.lead.value in roles or AccessRole.admin.value in roles

    @property
    def is_member(self) -> bool:
        return AccessRole.member.value in self.effective_roles

    @property
    def is_read_only(self) -> bool:
        return not (self.is_lead or self.is_member)

    @property
    def is_bot(self) -> bool:
        return self.account_type is AccountType.bot

    @property
    def is_worker_bot(self) -> bool:
        """A bot that works tasks like a member; it still never leads or logs in."""
        return self.is_bot and bool(self.can_work)

    @property
    def is_plain_bot(self) -> bool:
        """A bot that does not work tasks: proposes tasks and replies when
        tagged. A review bot counts too: it never claims, takes parts or is
        assigned."""
        return self.is_bot and not self.can_work

    @property
    def is_review_bot(self) -> bool:
        """A bot that approves or sends back agent work within narrow limits."""
        return self.is_bot and bool(self.can_review) and not self.can_work

    @property
    def work_role(self) -> Role:
        """The workflow rule set that applies (see transitions.py)."""
        if self.is_lead:
            return Role.leader
        if self.is_member:
            return Role.programmer
        return Role.viewer

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"<User {self.id} {self.email} {self.effective_roles}>"


class Task(Base):
    __tablename__ = "tasks"

    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    priority: Mapped[Priority] = mapped_column(
        _str_enum(Priority, "priority"), default=Priority.medium, nullable=False
    )
    status: Mapped[TaskStatus] = mapped_column(
        _str_enum(TaskStatus, "task_status"), default=TaskStatus.to_do, nullable=False, index=True
    )
    due_date: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # How hard the task is, set by the leader. See POINT_VALUES.
    points: Mapped[int] = mapped_column(Integer, default=DEFAULT_POINTS, nullable=False)

    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    assignee_1_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True, index=True)
    assignee_2_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True, index=True)

    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False, index=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow, nullable=False
    )

    # --- agent hub ---------------------------------------------------------
    side: Mapped[Side | None] = mapped_column(_str_enum(Side, "side"), nullable=True, index=True)
    tags: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    # File areas the work touches, for example ["qader_backend/apps/learning"].
    areas: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    # Rolling summary, rewritten by the claiming agent at each hand-back.
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Bumped on every change; writes may send expected_version.
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    # Leader-only visibility.
    restricted: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    # Any member may claim a pool task, not only its assignees.
    # Retired: the old "pool" box. Kept as a column so old rows load; nothing reads it.
    # `pool` below now answers whether the task is open to its side.
    pool_flag: Mapped[bool] = mapped_column("pool", Boolean, default=False, nullable=False)
    # Who asked for it: managers, stakeholders, team or scan. Requests come first in Impact.
    requested_by: Mapped[str | None] = mapped_column(String(12), nullable=True, index=True)
    requested_by_name: Mapped[str | None] = mapped_column(String(80), nullable=True)
    requested_at: Mapped[date | None] = mapped_column(Date, nullable=True)
    # Who the problem reaches: students, teachers, parents, managers, admins or team.
    audience: Mapped[str | None] = mapped_column(String(10), nullable=True, index=True)
    # Sensitive work: only a lead's chosen assignee takes it, never the side at large.
    assign_only: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0", nullable=False)
    # Where blocked / needs_confirm return to.
    resume_status: Mapped[TaskStatus | None] = mapped_column(
        _str_enum(TaskStatus, "resume_status"), nullable=True
    )
    created_kind: Mapped[ActorKind] = mapped_column(
        _str_enum(ActorKind, "created_kind"), default=ActorKind.human, nullable=False
    )
    created_agent: Mapped[str | None] = mapped_column(String(80), nullable=True)

    claimed_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    claim_agent: Mapped[str | None] = mapped_column(String(80), nullable=True)
    claim_branch: Mapped[str | None] = mapped_column(String(200), nullable=True)
    claim_expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # When the holder was reminded that the claim is idle (cleared on activity).
    claim_warned_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    deploy_state: Mapped[DeployState] = mapped_column(
        _str_enum(DeployState, "deploy_state"), default=DeployState.none, nullable=False
    )
    deploy_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    deployed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    drop_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    kind: Mapped[TaskKind] = mapped_column(
        _str_enum(TaskKind, "task_kind"), default=TaskKind.task, nullable=False
    )
    # The feedback post a lead made this task from (Feedback.task_id points
    # back). No foreign key: the two tables would otherwise depend on each other.
    from_feedback_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Subtasks: two levels only (a parent cannot itself have a parent).
    parent_id: Mapped[int | None] = mapped_column(ForeignKey("tasks.id"), nullable=True, index=True)
    # Same fingerprint, same problem: creating it again while one is open adds
    # a note to the open task instead (used by scanners).
    fingerprint: Mapped[str | None] = mapped_column(String(200), nullable=True, index=True)
    # The product area (payments, exams, ...), from the shared list in `areas_list`.
    # Not the same as `areas` above, which lists code paths.
    area_id: Mapped[int | None] = mapped_column(ForeignKey("areas_list.id"), nullable=True, index=True)

    creator: Mapped[User] = relationship(foreign_keys=[created_by], lazy="joined")
    area: Mapped["Area | None"] = relationship(foreign_keys=[area_id], lazy="joined")
    assignee_1: Mapped[User | None] = relationship(foreign_keys=[assignee_1_id], lazy="joined")
    assignee_2: Mapped[User | None] = relationship(foreign_keys=[assignee_2_id], lazy="joined")
    claimer: Mapped[User | None] = relationship(foreign_keys=[claimed_by], lazy="joined")
    events: Mapped[list[TaskEvent]] = relationship(
        back_populates="task", order_by="TaskEvent.timestamp"
    )
    comments: Mapped[list[Comment]] = relationship(
        back_populates="task", order_by="Comment.id", cascade="all, delete-orphan"
    )
    criteria: Mapped[list[Criterion]] = relationship(
        back_populates="task", order_by="Criterion.n", cascade="all, delete-orphan",
        foreign_keys="Criterion.task_id",
    )
    git_links: Mapped[list[GitLink]] = relationship(
        back_populates="task", order_by="GitLink.id", cascade="all, delete-orphan"
    )
    docs: Mapped[list[TaskDoc]] = relationship(
        back_populates="task", order_by="TaskDoc.id", cascade="all, delete-orphan"
    )
    files: Mapped[list[TaskFile]] = relationship(
        back_populates="task", order_by="TaskFile.id", cascade="all, delete-orphan"
    )
    context: Mapped[list[ContextLink]] = relationship(
        back_populates="task", order_by="ContextLink.id", cascade="all, delete-orphan"
    )
    parent: Mapped[Task | None] = relationship(
        remote_side="Task.id", foreign_keys=[parent_id], back_populates="children"
    )
    children: Mapped[list[Task]] = relationship(
        foreign_keys=[parent_id], back_populates="parent", order_by="Task.id"
    )
    incoming_links: Mapped[list[TaskLink]] = relationship(
        foreign_keys="TaskLink.to_task_id", viewonly=True, order_by="TaskLink.id"
    )
    outgoing_links: Mapped[list[TaskLink]] = relationship(
        foreign_keys="TaskLink.from_task_id", viewonly=True, order_by="TaskLink.id"
    )

    def open_blockers(self) -> list[int]:
        """Ids of open tasks that block this one."""
        return [
            link.from_task_id
            for link in self.incoming_links
            if link.kind is LinkKind.blocks and link.from_task.status not in CLOSED_STATUSES
        ]

    __table_args__ = (
        # The same person must not occupy both assignee slots.
        CheckConstraint(
            "assignee_2_id IS NULL OR assignee_1_id IS NULL OR assignee_1_id != assignee_2_id",
            name="ck_tasks_distinct_assignees",
        ),
        CheckConstraint(
            "points IN (%s)" % ", ".join(str(value) for value in POINT_VALUES),
            name="ck_tasks_points_on_scale",
        ),
    )

    @property
    def assignee_ids(self) -> list[int]:
        return [uid for uid in (self.assignee_1_id, self.assignee_2_id) if uid is not None]

    @hybrid_property
    def open_to_side(self) -> bool:
        """Anyone on the task's side may claim it: nobody is assigned, it is not
        restricted and a lead did not mark it assign-only. Work without an owner
        is free work."""
        return (not self.assign_only and not self.restricted
                and self.assignee_1_id is None and self.assignee_2_id is None)

    @open_to_side.expression
    def open_to_side(cls):
        return and_(cls.assign_only.is_(False), cls.restricted.is_(False),
                    cls.assignee_1_id.is_(None), cls.assignee_2_id.is_(None))

    @property
    def pool(self) -> bool:
        """API name kept for clients: true when the task is open to its side."""
        return self.open_to_side

    def claim_is_live(self, now: datetime) -> bool:
        return (
            self.claimed_by is not None
            and self.claim_expires_at is not None
            and self.claim_expires_at > now
        )

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"<Task {self.id} {self.status.value!r} {self.title!r}>"


class TaskEvent(Base):
    """Append-only audit log. Every KPI in the system is derived from these rows."""

    __tablename__ = "task_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    task_id: Mapped[int] = mapped_column(ForeignKey("tasks.id"), nullable=False, index=True)
    actor_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False, index=True)
    event_type: Mapped[EventType] = mapped_column(_str_enum(EventType, "event_type"), nullable=False)
    from_status: Mapped[TaskStatus | None] = mapped_column(
        _str_enum(TaskStatus, "from_status"), nullable=True
    )
    to_status: Mapped[TaskStatus | None] = mapped_column(
        _str_enum(TaskStatus, "to_status"), nullable=True
    )
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    timestamp: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False, index=True)
    actor_kind: Mapped[ActorKind] = mapped_column(
        _str_enum(ActorKind, "actor_kind"), default=ActorKind.human, nullable=False
    )
    agent_name: Mapped[str | None] = mapped_column(String(80), nullable=True)
    token_id: Mapped[int | None] = mapped_column(ForeignKey("api_tokens.id"), nullable=True)
    # Old and new values for field changes, claim details, link details.
    data: Mapped[dict | None] = mapped_column(JSON, nullable=True)

    task: Mapped[Task] = relationship(back_populates="events")
    actor: Mapped[User] = relationship(lazy="joined")

    __table_args__ = (Index("ix_task_events_task_ts", "task_id", "timestamp"),)

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"<TaskEvent {self.id} task={self.task_id} {self.event_type.value}>"


# The log is append-only by rule; these triggers make SQLite enforce it. The
# 0002 migration creates the same triggers on an existing database.
APPEND_ONLY_TRIGGERS: tuple[str, ...] = (
    "CREATE TRIGGER IF NOT EXISTS task_events_no_update BEFORE UPDATE ON task_events "
    "BEGIN SELECT RAISE(ABORT, 'task_events is append-only'); END",
    "CREATE TRIGGER IF NOT EXISTS task_events_no_delete BEFORE DELETE ON task_events "
    "BEGIN SELECT RAISE(ABORT, 'task_events is append-only'); END",
)
for _sql in APPEND_ONLY_TRIGGERS:
    event.listen(TaskEvent.__table__, "after_create", DDL(_sql).execute_if(dialect="sqlite"))


class ApiToken(Base):
    """Personal API token for agents. Only a SHA-256 of the secret is stored."""

    __tablename__ = "api_tokens"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    prefix: Mapped[str] = mapped_column(String(16), nullable=False, unique=True)
    secret_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    scopes: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # A bot token an admin issued for one agent (for example cs-agent-b). Writes
    # with it act as that agent whatever X-Agent says, and claims, `mine` and
    # notifications follow the user plus this name. None: the old behaviour.
    agent_name: Mapped[str | None] = mapped_column(String(80), nullable=True)
    # Review bot tokens only: the task sides this token may approve, send back
    # and tag, for example ["be", "fe"]. Empty or None: none.
    review_sides: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)

    user: Mapped[User] = relationship(lazy="joined")


class Comment(Base):
    __tablename__ = "comments"

    id: Mapped[int] = mapped_column(primary_key=True)
    task_id: Mapped[int] = mapped_column(ForeignKey("tasks.id"), nullable=False, index=True)
    author_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    actor_kind: Mapped[ActorKind] = mapped_column(
        _str_enum(ActorKind, "comment_actor_kind"), default=ActorKind.human, nullable=False
    )
    agent_name: Mapped[str | None] = mapped_column(String(80), nullable=True)
    kind: Mapped[CommentKind] = mapped_column(
        _str_enum(CommentKind, "comment_kind"), default=CommentKind.note, nullable=False
    )
    body: Mapped[str] = mapped_column(Text, nullable=False)
    # One level of threading: replies point at a top-level comment.
    parent_id: Mapped[int | None] = mapped_column(ForeignKey("comments.id"), nullable=True)
    # A question is addressed to one person.
    to_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True, index=True)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    resolved_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)

    task: Mapped[Task] = relationship(back_populates="comments")
    author: Mapped[User] = relationship(foreign_keys=[author_id], lazy="joined")
    to_user: Mapped[User | None] = relationship(foreign_keys=[to_user_id], lazy="joined")


class Criterion(Base):
    """One acceptance criterion: a numbered, checkable line of "done"."""

    __tablename__ = "task_criteria"

    id: Mapped[int] = mapped_column(primary_key=True)
    task_id: Mapped[int] = mapped_column(ForeignKey("tasks.id"), nullable=False, index=True)
    n: Mapped[int] = mapped_column(Integer, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    state: Mapped[CriterionState] = mapped_column(
        _str_enum(CriterionState, "criterion_state"), default=CriterionState.open, nullable=False
    )
    evidence: Mapped[str | None] = mapped_column(Text, nullable=True)
    checked_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    checked_kind: Mapped[ActorKind | None] = mapped_column(
        _str_enum(ActorKind, "checked_kind"), nullable=True
    )
    checked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    # Set when someone took this part: the subtask made from it.
    subtask_id: Mapped[int | None] = mapped_column(ForeignKey("tasks.id"), nullable=True, index=True)

    task: Mapped[Task] = relationship(back_populates="criteria", foreign_keys=[task_id])
    subtask: Mapped["Task | None"] = relationship(foreign_keys=[subtask_id], lazy="joined")

    __table_args__ = (UniqueConstraint("task_id", "n", name="uq_task_criteria_n"),)


class GitLink(Base):
    __tablename__ = "git_links"

    id: Mapped[int] = mapped_column(primary_key=True)
    task_id: Mapped[int] = mapped_column(ForeignKey("tasks.id"), nullable=False, index=True)
    repo: Mapped[str] = mapped_column(String(200), nullable=False)
    kind: Mapped[GitLinkKind] = mapped_column(_str_enum(GitLinkKind, "git_link_kind"), nullable=False)
    # Branch name, PR number or full commit hash.
    ref: Mapped[str] = mapped_column(String(200), nullable=False)
    url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    title: Mapped[str | None] = mapped_column(String(300), nullable=True)
    # open, merged, closed (PRs and branches).
    state: Mapped[str | None] = mapped_column(String(20), nullable=True)
    # PRs: the branch it merges into, and when it merged (from the webhook).
    base_ref: Mapped[str | None] = mapped_column(String(200), nullable=True)
    merged_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    actor_kind: Mapped[ActorKind] = mapped_column(
        _str_enum(ActorKind, "git_actor_kind"), default=ActorKind.human, nullable=False
    )
    added_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)

    task: Mapped[Task] = relationship(back_populates="git_links")

    __table_args__ = (
        UniqueConstraint("task_id", "repo", "kind", "ref", name="uq_git_links_ref"),
    )


class DocKind(str, enum.Enum):
    spec = "spec"
    plan = "plan"
    notes = "notes"
    test_plan = "test_plan"
    decision = "decision"
    handover = "handover"
    other = "other"


class TaskDoc(Base):
    """A Markdown document on a task (spec, plan, notes...). Every save is a
    new full version, so history, diffs and restores stay simple."""

    __tablename__ = "task_docs"

    id: Mapped[int] = mapped_column(primary_key=True)
    task_id: Mapped[int] = mapped_column(ForeignKey("tasks.id"), nullable=False, index=True)
    slug: Mapped[str] = mapped_column(String(60), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    kind: Mapped[DocKind] = mapped_column(_str_enum(DocKind, "doc_kind"), default=DocKind.notes, nullable=False)
    current_version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)

    task: Mapped[Task] = relationship(back_populates="docs")
    versions: Mapped[list[TaskDocVersion]] = relationship(
        back_populates="doc", order_by="TaskDocVersion.n", cascade="all, delete-orphan"
    )

    __table_args__ = (UniqueConstraint("task_id", "slug", name="uq_task_docs_slug"),)


class TaskDocVersion(Base):
    __tablename__ = "task_doc_versions"

    id: Mapped[int] = mapped_column(primary_key=True)
    doc_id: Mapped[int] = mapped_column(ForeignKey("task_docs.id"), nullable=False, index=True)
    n: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    note: Mapped[str | None] = mapped_column(String(300), nullable=True)
    author_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    actor_kind: Mapped[ActorKind] = mapped_column(
        _str_enum(ActorKind, "doc_actor_kind"), default=ActorKind.human, nullable=False
    )
    agent_name: Mapped[str | None] = mapped_column(String(80), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)

    doc: Mapped[TaskDoc] = relationship(back_populates="versions")
    author: Mapped[User] = relationship(lazy="joined")

    __table_args__ = (UniqueConstraint("doc_id", "n", name="uq_task_doc_versions_n"),)


class TaskFile(Base):
    """An uploaded attachment (screenshot, PDF, log). Stored on disk by hash."""

    __tablename__ = "task_files"

    id: Mapped[int] = mapped_column(primary_key=True)
    task_id: Mapped[int] = mapped_column(ForeignKey("tasks.id"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    mime: Mapped[str] = mapped_column(String(100), nullable=False)
    size: Mapped[int] = mapped_column(Integer, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    note: Mapped[str | None] = mapped_column(String(300), nullable=True)
    uploaded_by: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    actor_kind: Mapped[ActorKind] = mapped_column(
        _str_enum(ActorKind, "file_actor_kind"), default=ActorKind.human, nullable=False
    )
    agent_name: Mapped[str | None] = mapped_column(String(80), nullable=True)
    removed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)

    task: Mapped[Task] = relationship(back_populates="files")
    uploader: Mapped[User] = relationship(lazy="joined")


class ContextKind(str, enum.Enum):
    # A file in a git repo: plan, doc, contract section.
    repo_path = "repo_path"
    # A web page on an allowed host.
    url = "url"


class ContextLink(Base):
    """Where to read more: a repo document or a page, with a short summary,
    so an agent knows what exists before it opens anything."""

    __tablename__ = "task_context"

    id: Mapped[int] = mapped_column(primary_key=True)
    task_id: Mapped[int] = mapped_column(ForeignKey("tasks.id"), nullable=False, index=True)
    kind: Mapped[ContextKind] = mapped_column(_str_enum(ContextKind, "context_kind"), nullable=False)
    repo: Mapped[str | None] = mapped_column(String(200), nullable=True)
    path: Mapped[str | None] = mapped_column(String(400), nullable=True)
    # Branch or tag the path lives on, and the commit it was read at.
    ref: Mapped[str | None] = mapped_column(String(200), nullable=True)
    commit: Mapped[str | None] = mapped_column(String(40), nullable=True)
    url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    added_by: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    actor_kind: Mapped[ActorKind] = mapped_column(
        _str_enum(ActorKind, "context_actor_kind"), default=ActorKind.human, nullable=False
    )
    agent_name: Mapped[str | None] = mapped_column(String(80), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)

    task: Mapped[Task] = relationship(back_populates="context")
    adder: Mapped[User] = relationship(lazy="joined")


event.listen(
    TaskDocVersion.__table__,
    "after_create",
    DDL(
        "CREATE TRIGGER IF NOT EXISTS task_doc_versions_no_update BEFORE UPDATE ON task_doc_versions "
        "BEGIN SELECT RAISE(ABORT, 'task_doc_versions is append-only'); END"
    ).execute_if(dialect="sqlite"),
)


class NotifyKind(str, enum.Enum):
    assigned = "assigned"
    question = "question"
    answered = "answered"
    mention = "mention"
    review = "review"
    rejected = "rejected"
    approved = "approved"
    proposal = "proposal"
    # From the hub itself: an idle claim, and a claim it freed.
    claim_idle = "claim_idle"
    claim_freed = "claim_freed"
    # The feedback board: a new post, a reply, a status change. These rows
    # carry `feedback_id` and no task.
    feedback_new = "feedback_new"
    feedback_reply = "feedback_reply"
    feedback_status = "feedback_status"
    # Messages: one that needs your answer, one just for information, a reply.
    # These rows carry `message_thread_id` and no task.
    message_ask = "message_ask"
    message_new = "message_new"
    message_reply = "message_reply"


# What a person gets by email unless they change it. Leads also get
# review and proposal, which only leads receive at all.
# Who a task's problem reaches, in Impact order (unset sorts between admins and team).
REQUESTERS: tuple[str, ...] = ("managers", "stakeholders", "team", "scan")
AUDIENCES: tuple[str, ...] = ("students", "teachers", "parents", "managers", "admins", "team")

DEFAULT_EMAIL_KINDS: tuple[str, ...] = (
    "assigned", "question", "answered", "mention", "rejected", "review", "proposal",
    "feedback_new", "feedback_reply", "feedback_status",
    "message_ask", "message_reply",
)


class Notification(Base):
    """One thing a person should know about. Shown in the app; also an
    outbox row for the email sender, which batches pending rows per person."""

    __tablename__ = "notifications"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False, index=True)
    # One of the three is set: the task, the feedback post or the message
    # thread the row is about.
    task_id: Mapped[int | None] = mapped_column(ForeignKey("tasks.id"), nullable=True)
    feedback_id: Mapped[int | None] = mapped_column(ForeignKey("feedback.id"), nullable=True, index=True)
    message_thread_id: Mapped[int | None] = mapped_column(
        ForeignKey("message_threads.id"), nullable=True, index=True
    )
    message_text_id: Mapped[int | None] = mapped_column(ForeignKey("message_texts.id"), nullable=True)
    # The comment that caused it (question, answer, mention), so an agent can
    # reply to exactly that comment.
    comment_id: Mapped[int | None] = mapped_column(ForeignKey("comments.id"), nullable=True)
    kind: Mapped[NotifyKind] = mapped_column(_str_enum(NotifyKind, "notify_kind"), nullable=False)
    actor_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    actor_kind: Mapped[ActorKind] = mapped_column(
        _str_enum(ActorKind, "notify_actor_kind"), default=ActorKind.human, nullable=False
    )
    agent_name: Mapped[str | None] = mapped_column(String(80), nullable=True)
    # For a user whose tokens carry agent names: the one agent this row is for.
    # None: the row for the user's web login and tokens without an agent name.
    for_agent: Mapped[str | None] = mapped_column(String(80), nullable=True)
    # Short excerpt; empty for restricted tasks.
    text: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False, index=True)
    read_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # pending -> sent | skipped | failed
    email_state: Mapped[str] = mapped_column(String(8), default="skipped", nullable=False, index=True)
    email_attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    emailed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    email_error: Mapped[str | None] = mapped_column(String(300), nullable=True)

    user: Mapped[User] = relationship(foreign_keys=[user_id], lazy="joined")
    actor: Mapped[User | None] = relationship(foreign_keys=[actor_id], lazy="joined")
    task: Mapped[Task | None] = relationship(lazy="joined")
    feedback: Mapped["Feedback | None"] = relationship(lazy="joined", foreign_keys=[feedback_id])
    message: Mapped["MessageThread | None"] = relationship(foreign_keys=[message_thread_id])


class Area(Base):
    """A product area tasks belong to. Anyone may add one, after the hub checks
    for an existing area with a similar name or alias; leads rename and merge.
    A merged area keeps its row (merged_into_id) so old references resolve."""

    __tablename__ = "areas_list"

    id: Mapped[int] = mapped_column(primary_key=True)
    slug: Mapped[str] = mapped_column(String(60), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Other words people use for it, in any language.
    aliases: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    parent_id: Mapped[int | None] = mapped_column(ForeignKey("areas_list.id"), nullable=True)
    merged_into_id: Mapped[int | None] = mapped_column(ForeignKey("areas_list.id"), nullable=True)
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    actor_kind: Mapped[ActorKind] = mapped_column(
        _str_enum(ActorKind, "area_actor_kind"), default=ActorKind.human, nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)


class TaskLink(Base):
    __tablename__ = "task_links"

    id: Mapped[int] = mapped_column(primary_key=True)
    from_task_id: Mapped[int] = mapped_column(ForeignKey("tasks.id"), nullable=False, index=True)
    to_task_id: Mapped[int] = mapped_column(ForeignKey("tasks.id"), nullable=False, index=True)
    kind: Mapped[LinkKind] = mapped_column(_str_enum(LinkKind, "link_kind"), nullable=False)
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    actor_kind: Mapped[ActorKind] = mapped_column(
        _str_enum(ActorKind, "link_actor_kind"), default=ActorKind.human, nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)

    from_task: Mapped[Task] = relationship(foreign_keys=[from_task_id], lazy="joined")
    to_task: Mapped[Task] = relationship(foreign_keys=[to_task_id], lazy="joined")

    __table_args__ = (
        UniqueConstraint("from_task_id", "to_task_id", "kind", name="uq_task_links"),
        CheckConstraint("from_task_id != to_task_id", name="ck_task_links_not_self"),
    )


class LogQuery(Base):
    """One read of the platform logs: who asked, what, and how many lines came
    back. Written for every query that reached Loki, ok or failed."""

    __tablename__ = "log_queries"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False, index=True)
    actor_kind: Mapped[ActorKind] = mapped_column(
        _str_enum(ActorKind, "log_query_actor_kind"), default=ActorKind.human, nullable=False
    )
    agent_name: Mapped[str | None] = mapped_column(String(80), nullable=True)
    token_id: Mapped[int | None] = mapped_column(ForeignKey("api_tokens.id"), nullable=True)
    env: Mapped[str] = mapped_column(String(10), nullable=False)
    # env, service, level, q, since, limit, before as sent.
    params: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    line_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    # ok or error
    outcome: Mapped[str] = mapped_column(String(8), default="ok", nullable=False)
    duration_ms: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False, index=True)

    user: Mapped[User] = relationship(lazy="joined")


# --- Claude login sharing ----------------------------------------------------
# Shared Claude subscription accounts. A Google Apps Script in the relay
# mailbox posts each Anthropic email (login code or link) to /claude/ingest;
# the hub shows it only to the person holding that account at the time.
# No owner email addresses are stored: the relay sends short names (a1, a2...).


class ClaudeAccount(Base):
    __tablename__ = "claude_accounts"

    id: Mapped[int] = mapped_column(primary_key=True)
    # Short name used everywhere (qlogin, the relay script): a1, a2, ...
    name: Mapped[str] = mapped_column(String(20), unique=True, nullable=False)
    label: Mapped[str | None] = mapped_column(String(120), nullable=True)
    # The address people sign in to Claude with. Set by admins on the server
    # (PUT /claude/accounts/{name}); shown to everyone who sees the account.
    email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # "team": people with the member or lead role see it and may hold it;
    # "admin": admins only.
    visibility: Mapped[str] = mapped_column(String(10), default="admin", nullable=False)
    sort: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    # Usage and login ends, pushed by the status job (POST /claude/status).
    session_pct: Mapped[int | None] = mapped_column(Integer, nullable=True)
    session_resets_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    weekly_pct: Mapped[int | None] = mapped_column(Integer, nullable=True)
    weekly_resets_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # The separate weekly limit for the Fable model.
    fable_pct: Mapped[int | None] = mapped_column(Integer, nullable=True)
    fable_resets_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # Machines this account is signed in on: [{"host": "CS", "ends_at": iso, "level": "ok"}].
    logins: Mapped[list[dict]] = mapped_column(JSON, default=list, nullable=False)
    status_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # The relay's last email for this account (items purge after a day).
    last_relayed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)


class ClaudeRelayState(Base):
    """One row: when the relay last checked in, and the alerts sent about it."""

    __tablename__ = "claude_relay_state"

    id: Mapped[int] = mapped_column(primary_key=True)
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # When the "relay is silent" alert went out for the current outage.
    silent_alerted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # Recent alerts, newest first: [{"at": iso, "key": str, "text": str}].
    alerts: Mapped[list[dict]] = mapped_column(JSON, default=list, nullable=False)
    # The page is hidden from the team until an admin shows it (PUT /claude/visibility).
    team_visible: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)


class ClaudeFleetSnapshot(Base):
    """One push of the agent fleet from the coding server (POST /claude/fleet):
    the run mode and every registered seat. The newest row is the live view;
    rows older than `claude_fleet_keep_hours` are deleted on the next push."""

    __tablename__ = "claude_fleet_snapshots"

    id: Mapped[int] = mapped_column(primary_key=True)
    received_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False, index=True)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # {"mode": "default", "why": str, "since": iso, "forced_until": iso | None, "forced_by": str | None}
    mode: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    # [{"name", "server", "role", "state", "account", "mode", "task", "progress_at", "owner", "reach",
    #   "hub_agent", "aliases"}]
    seats: Mapped[list[dict]] = mapped_column(JSON, default=list, nullable=False)
    unregistered: Mapped[int] = mapped_column(Integer, default=0, nullable=False)


class ClaudeHold(Base):
    """One person using one account for a few minutes. While it runs, nobody
    else may hold the account, and login emails go to this person only."""

    __tablename__ = "claude_holds"

    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("claude_accounts.id"), nullable=False, index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    ends_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    released_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # An admin's hold: others see "busy" with no name, and it stays out of the history.
    hidden: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    # The holder said the sign-in worked.
    signed_in_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # A login email was attached to this hold (first one).
    code_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # The holder pressed Show on one of its emails (first time).
    revealed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    user: Mapped[User] = relationship(lazy="joined")


class ClaudeLoginItem(Base):
    """One relayed email. Purged after a day; a code only matters for minutes."""

    __tablename__ = "claude_login_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    message_id: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)
    account_id: Mapped[int | None] = mapped_column(
        ForeignKey("claude_accounts.id"), nullable=True, index=True
    )
    # login_code, login_link, gmail_forwarding, notice
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    code: Mapped[str | None] = mapped_column(String(20), nullable=True)
    link: Mapped[str | None] = mapped_column(Text, nullable=True)
    subject: Mapped[str | None] = mapped_column(String(255), nullable=True)
    requester: Mapped[str | None] = mapped_column(String(255), nullable=True)
    received_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    # The hold that was running when it arrived; NULL means admins only.
    hold_id: Mapped[int | None] = mapped_column(ForeignKey("claude_holds.id"), nullable=True)


class ClaudeAudit(Base):
    """Who held, released or revealed which account, and when."""

    __tablename__ = "claude_audit"

    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int | None] = mapped_column(ForeignKey("claude_accounts.id"), nullable=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    # hold, extend, release, reveal, signed_in, show, hide
    action: Mapped[str] = mapped_column(String(20), nullable=False)
    item_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)


# --- Feedback board -------------------------------------------------------------


class FeedbackType(str, enum.Enum):
    suggestion = "suggestion"
    bug = "bug"
    request = "request"
    question = "question"


class FeedbackStatus(str, enum.Enum):
    new = "new"
    seen = "seen"
    # A task exists for it (`Feedback.task_id`).
    planned = "planned"
    done = "done"
    declined = "declined"
    duplicate = "duplicate"


FEEDBACK_OPEN: frozenset[FeedbackStatus] = frozenset(
    {FeedbackStatus.new, FeedbackStatus.seen, FeedbackStatus.planned}
)


class Feedback(Base):
    """A suggestion, bug, request or question anyone on the team (or an agent)
    posts. Everyone reads every post and its answer. A lead can turn one into
    a task; the two then point at each other."""

    __tablename__ = "feedback"

    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    body: Mapped[str | None] = mapped_column(Text, nullable=True)
    type: Mapped[FeedbackType] = mapped_column(_str_enum(FeedbackType, "feedback_type"), nullable=False)
    status: Mapped[FeedbackStatus] = mapped_column(
        _str_enum(FeedbackStatus, "feedback_status"), default=FeedbackStatus.new, nullable=False, index=True
    )
    # Why it was declined, or a note on any other status.
    status_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    area_id: Mapped[int | None] = mapped_column(ForeignKey("areas_list.id"), nullable=True)
    # Who should answer. None: the admins.
    for_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    author_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False, index=True)
    actor_kind: Mapped[ActorKind] = mapped_column(
        _str_enum(ActorKind, "feedback_actor_kind"), default=ActorKind.human, nullable=False
    )
    agent_name: Mapped[str | None] = mapped_column(String(80), nullable=True)
    duplicate_of_id: Mapped[int | None] = mapped_column(ForeignKey("feedback.id"), nullable=True)
    task_id: Mapped[int | None] = mapped_column(ForeignKey("tasks.id"), nullable=True)
    votes_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    comments_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    # The newest reply, for the "recently answered" sort.
    last_reply_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)

    author: Mapped[User] = relationship(foreign_keys=[author_id], lazy="joined")
    for_user: Mapped[User | None] = relationship(foreign_keys=[for_user_id], lazy="joined")
    area: Mapped[Area | None] = relationship(lazy="joined")
    task: Mapped[Task | None] = relationship(foreign_keys=[task_id], lazy="joined")
    comments: Mapped[list["FeedbackComment"]] = relationship(
        back_populates="feedback", order_by="FeedbackComment.id", lazy="select"
    )
    votes: Mapped[list["FeedbackVote"]] = relationship(back_populates="feedback", lazy="select")

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"<Feedback F-{self.id} {self.status.value!r} {self.title!r}>"


class FeedbackVote(Base):
    """One "+1" per person per post."""

    __tablename__ = "feedback_votes"

    feedback_id: Mapped[int] = mapped_column(ForeignKey("feedback.id"), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)

    feedback: Mapped[Feedback] = relationship(back_populates="votes")
    user: Mapped[User] = relationship(lazy="joined")


class FeedbackComment(Base):
    __tablename__ = "feedback_comments"

    id: Mapped[int] = mapped_column(primary_key=True)
    feedback_id: Mapped[int] = mapped_column(ForeignKey("feedback.id"), nullable=False, index=True)
    author_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    actor_kind: Mapped[ActorKind] = mapped_column(
        _str_enum(ActorKind, "feedback_comment_actor_kind"), default=ActorKind.human, nullable=False
    )
    agent_name: Mapped[str | None] = mapped_column(String(80), nullable=True)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)

    feedback: Mapped[Feedback] = relationship(back_populates="comments")
    author: Mapped[User] = relationship(lazy="joined")


class FeedbackSettings(Base):
    """One row. The board is hidden from the team until an admin shows it
    (PUT /feedback/visibility)."""

    __tablename__ = "feedback_settings"

    id: Mapped[int] = mapped_column(primary_key=True)
    team_visible: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)


class MessageThread(Base):
    """One message and the replies under it. Seen by the people in it and by
    nobody else (see app/routers/messages.py)."""

    __tablename__ = "message_threads"

    id: Mapped[int] = mapped_column(primary_key=True)
    subject: Mapped[str] = mapped_column(String(200), nullable=False)
    # Set when an admin hid the first text: the subject goes with it.
    subject_hidden: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0", nullable=False)
    # Set by the sender. False: just for information.
    needs_answer: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0", nullable=False)
    # Sent with "everybody". Who that was at the time is in `people`.
    to_all: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0", nullable=False)
    author_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False, index=True)
    actor_kind: Mapped[ActorKind] = mapped_column(
        _str_enum(ActorKind, "message_actor_kind"), default=ActorKind.human, nullable=False
    )
    agent_name: Mapped[str | None] = mapped_column(String(80), nullable=True)
    task_id: Mapped[int | None] = mapped_column(ForeignKey("tasks.id"), nullable=True)
    replies_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    last_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    author: Mapped[User] = relationship(foreign_keys=[author_id], lazy="joined")
    task: Mapped[Task | None] = relationship(foreign_keys=[task_id])
    texts: Mapped[list["MessageText"]] = relationship(order_by="MessageText.id", viewonly=True)
    people: Mapped[list["MessagePerson"]] = relationship(order_by="MessagePerson.user_id", viewonly=True)


class MessageText(Base):
    """What somebody wrote in a thread; the first one is the message itself."""

    __tablename__ = "message_texts"

    id: Mapped[int] = mapped_column(primary_key=True)
    thread_id: Mapped[int] = mapped_column(ForeignKey("message_threads.id"), nullable=False, index=True)
    author_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False, index=True)
    actor_kind: Mapped[ActorKind] = mapped_column(
        _str_enum(ActorKind, "message_text_actor_kind"), default=ActorKind.human, nullable=False
    )
    agent_name: Mapped[str | None] = mapped_column(String(80), nullable=True)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    edited_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # An admin hid it. The row stays; no answer of the API carries the words.
    hidden_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    hidden_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)

    author: Mapped[User] = relationship(foreign_keys=[author_id], lazy="joined")
    hidden_by: Mapped[User | None] = relationship(foreign_keys=[hidden_by_id], lazy="joined")


class MessagePerson(Base):
    """One person in a thread: the sender or somebody it was sent to."""

    __tablename__ = "message_people"

    thread_id: Mapped[int] = mapped_column(ForeignKey("message_threads.id"), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), primary_key=True, index=True)
    is_sender: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0", nullable=False)
    # First time the person opened it. Never set by the person's agent.
    read_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_read_text_id: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    # Their first reply, and the agent that wrote it for them, if one did.
    answered_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    answered_agent: Mapped[str | None] = mapped_column(String(80), nullable=True)

    user: Mapped[User] = relationship(lazy="joined")
