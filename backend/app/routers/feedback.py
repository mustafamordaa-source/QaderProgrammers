"""The feedback board: suggestions, bugs, requests and questions from the team
and its agents, with votes, a comment thread and one lead action that turns a
post into a task.

Who may do what:

- The board starts hidden from the team (`feedback_settings.team_visible`):
  until an admin shows it (`PUT /feedback/visibility`), only admins can use it
  and everyone else gets 404.
- Once shown, everyone with an account reads every post. Members, leads and
  admins post, comment and vote; a viewer only reads.
- An agent posts and comments through an API token with `feedback:write`
  (reads need `feedback:read`); the post shows the agent's name. Agents never
  vote. A bot holds these scopes only when an admin gave them to its token.
- Leads and admins set the status, the area and the "for" person; the author
  edits the text while the post is new, and may close their own post as done
  or withdraw it.
- `POST /feedback/{id}/task` (leads) makes a task through the same code path
  as `POST /tasks` and links the two.
"""

from __future__ import annotations

import re
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app import lint
from app.deps import Auth, AuthCtx, CurrentUser, DbSession, require_admin, require_human, require_scope
from app.models import (
    FEEDBACK_OPEN,
    ActorKind,
    Feedback,
    FeedbackComment,
    FeedbackSettings,
    FeedbackStatus,
    FeedbackType,
    FeedbackVote,
    NotifyKind,
    Priority,
    Side,
    Task,
    TaskKind,
    TaskStatus,
    User,
    utcnow,
)
from app.notify import admins, by_handles, leads, mentioned_handles, notify_feedback
from app.paging import Page, count_rows
from app.schemas import AreaBrief, TaskCreate, UserBrief
from app.similarity import DUPLICATE, RELATED, Doc, rank

router = APIRouter(prefix="/feedback", tags=["feedback"])

FS = FeedbackStatus
SIMILAR_FLOOR = 50
REF_RE = re.compile(r"^(?:f[-\s]?)?(\d{1,9})$", re.IGNORECASE)
# The task kind a post becomes, by type.
TASK_KIND = {
    FeedbackType.bug: TaskKind.bug,
    FeedbackType.suggestion: TaskKind.feature,
    FeedbackType.request: TaskKind.feature,
    FeedbackType.question: TaskKind.chore,
}
STATE_FILTERS: dict[str, tuple[FeedbackStatus, ...]] = {
    "open": tuple(sorted(FEEDBACK_OPEN, key=lambda s: s.value)),
    "done": (FS.done,),
    "declined": (FS.declined, FS.duplicate),
}
WITHDRAWN = "Withdrawn by the author"


# --- the hidden switch --------------------------------------------------------


def _settings(db: Session) -> FeedbackSettings:
    row = db.get(FeedbackSettings, 1)
    if row is None:
        row = FeedbackSettings(id=1, team_visible=False)
        db.add(row)
        db.flush()
    return row


def team_visible(db: Session) -> bool:
    row = db.get(FeedbackSettings, 1)
    return bool(row and row.team_visible)


def can_see(db: Session, user: User) -> bool:
    """Admins always; everyone else once an admin has shown the board."""
    return user.is_admin or team_visible(db)


def require_shown(user: CurrentUser, db: DbSession) -> None:
    # 404, not 403: while hidden, the board does not exist for the team.
    if not can_see(db, user):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not found")


SHOWN = [Depends(require_shown)]


# --- shapes -------------------------------------------------------------------


class TaskMini(BaseModel):
    id: int
    key: str
    # Left out when the caller may not read the task.
    title: str | None = None
    status: TaskStatus | None = None


class FeedbackCommentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    feedback_id: int
    author: UserBrief
    actor_kind: ActorKind
    agent_name: str | None = None
    body: str
    created_at: datetime
    # Filled on create: who the hub told.
    notified: list[str] = []


class SimilarPost(BaseModel):
    id: int
    key: str
    title: str
    type: FeedbackType
    status: FeedbackStatus
    votes_count: int
    score: int
    # duplicate (90+), related (75+), similar (50+)
    band: str


class FeedbackOut(BaseModel):
    id: int
    key: str
    title: str
    body: str | None
    type: FeedbackType
    status: FeedbackStatus
    status_reason: str | None = None
    area: AreaBrief | None = None
    # Who should answer; null means the admins.
    for_user: UserBrief | None = None
    author: UserBrief
    actor_kind: ActorKind
    agent_name: str | None = None
    duplicate_of_id: int | None = None
    task: TaskMini | None = None
    votes_count: int
    comments_count: int
    last_reply_at: datetime | None = None
    created_at: datetime
    updated_at: datetime
    # For the caller.
    voted: bool = False
    mine: bool = False
    can_edit: bool = False
    can_set_status: bool = False
    can_close_own: bool = False


class FeedbackDetailOut(FeedbackOut):
    comments: list[FeedbackCommentOut] = []
    voters: list[UserBrief] = []
    # Posts a lead marked as a duplicate of this one.
    duplicates: list[int] = []
    # Filled on create: open posts that look like this one.
    similar: list[SimilarPost] = []


class FeedbackCreate(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    title: str = Field(min_length=1, max_length=200)
    body: str | None = Field(default=None, max_length=20_000)
    type: FeedbackType = FeedbackType.suggestion
    # Area slug, name or alias.
    area: str | None = Field(default=None, max_length=120)
    # Handle or id of the person who should answer. Left out: the admins.
    for_user: str | None = Field(default=None, alias="for", max_length=80)

    @field_validator("title")
    @classmethod
    def _title(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("title must not be blank")
        return v


class FeedbackUpdate(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    title: str | None = Field(default=None, min_length=1, max_length=200)
    body: str | None = Field(default=None, max_length=20_000)
    type: FeedbackType | None = None
    # "" clears it.
    area: str | None = Field(default=None, max_length=120)
    # "" hands it back to the admins.
    for_user: str | None = Field(default=None, alias="for", max_length=80)
    status: FeedbackStatus | None = None
    # Required for declined; a note on any other status.
    reason: str | None = Field(default=None, max_length=2_000)
    # With status "duplicate": the post to keep (12 or "F-12").
    duplicate_of: int | str | None = None
    # Leads: link a task that already exists (null unlinks).
    task_id: int | None = None


class VisibilityIn(BaseModel):
    visible: bool


class MakeTask(BaseModel):
    """Everything is optional: the title, text, kind and area come from the post."""

    title: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=20_000)
    kind: TaskKind | None = None
    side: Side | None = None
    priority: Priority | None = None
    points: int | None = None
    # backlog or to_do (the default).
    status: TaskStatus | None = None
    duplicate_reason: str | None = Field(default=None, max_length=500)


class FeedbackCommentCreate(BaseModel):
    body: str = Field(min_length=1, max_length=20_000)

    @field_validator("body")
    @classmethod
    def _body(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("body must not be blank")
        return v


# --- helpers ------------------------------------------------------------------


def key_of(feedback_id: int) -> str:
    return f"F-{feedback_id}"


def _parse_ref(ref: int | str) -> int:
    match = REF_RE.match(str(ref).strip())
    if match is None:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                            detail=f"'{ref}' is not a feedback id (use 12 or F-12)")
    return int(match.group(1))


def _get_or_404(db: Session, ref: int | str) -> Feedback:
    post = db.get(Feedback, _parse_ref(ref))
    if post is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Feedback post not found")
    return post


def _assert_can_write(user: User) -> None:
    if user.is_read_only and not user.is_bot:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Viewer accounts are read-only")


def _person(db: Session, ref: str) -> User:
    """The "for" person: an active person, by handle or id."""
    ref = ref.strip().lstrip("@")
    user = db.get(User, int(ref)) if ref.isdigit() else db.scalar(select(User).where(User.handle == ref.lower()))
    if user is None or not user.is_active or user.is_bot:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                            detail=f"for: no active person '{ref}' (use a handle or an id)")
    return user


def _task_mini(task: Task | None, user: User) -> TaskMini | None:
    if task is None:
        return None
    from app.routers.tasks import _can_see

    if not _can_see(task, user):
        return TaskMini(id=task.id, key=f"HUB-{task.id}")
    return TaskMini(id=task.id, key=f"HUB-{task.id}", title=task.title, status=task.status)


def _is_author(post: Feedback, user: User) -> bool:
    return post.author_id == user.id


def _out(post: Feedback, user: User, voted: bool, model=FeedbackOut, **extra):
    mine = _is_author(post, user)
    writer = not user.is_read_only or user.is_bot
    return model(
        id=post.id,
        key=key_of(post.id),
        title=post.title,
        body=post.body,
        type=post.type,
        status=post.status,
        status_reason=post.status_reason,
        area=AreaBrief.model_validate(post.area) if post.area else None,
        for_user=UserBrief.model_validate(post.for_user) if post.for_user else None,
        author=UserBrief.model_validate(post.author),
        actor_kind=post.actor_kind,
        agent_name=post.agent_name,
        duplicate_of_id=post.duplicate_of_id,
        task=_task_mini(post.task, user),
        votes_count=post.votes_count,
        comments_count=post.comments_count,
        last_reply_at=post.last_reply_at,
        created_at=post.created_at,
        updated_at=post.updated_at,
        voted=voted,
        mine=mine,
        can_edit=writer and mine and post.status is FS.new,
        can_set_status=user.is_lead and not user.is_bot,
        can_close_own=writer and mine and post.status in FEEDBACK_OPEN,
        **extra,
    )


def _detail(db: Session, post: Feedback, user: User, **extra) -> FeedbackDetailOut:
    voters = [v.user for v in sorted(post.votes, key=lambda v: v.created_at)]
    duplicates = list(db.scalars(select(Feedback.id).where(Feedback.duplicate_of_id == post.id).order_by(Feedback.id)))
    return _out(
        post, user, any(v.id == user.id for v in voters), FeedbackDetailOut,
        comments=[FeedbackCommentOut.model_validate(c) for c in post.comments],
        voters=[UserBrief.model_validate(u) for u in voters],
        duplicates=duplicates,
        **extra,
    )


def _voter_users(post: Feedback) -> list[User]:
    return [v.user for v in post.votes]


def _answerers(db: Session, post: Feedback) -> list[User]:
    """Who a new post is for: the named person, or the admins."""
    return [post.for_user] if post.for_user is not None else admins(db)


def _similar(db: Session, title: str, body: str | None, exclude: set[int], limit: int = 5) -> list[SimilarPost]:
    """Open posts that look like this text, best first."""
    posts = [p for p in db.scalars(select(Feedback).where(Feedback.status.in_(list(FEEDBACK_OPEN))))
             if p.id not in exclude]
    by_id = {p.id: p for p in posts}
    ranked = rank(Doc(0, title, body or ""), [Doc(p.id, p.title, p.body or "") for p in posts])
    out = []
    for post_id, score in ranked:
        if score < SIMILAR_FLOOR or len(out) >= limit:
            break
        p = by_id[post_id]
        band = "duplicate" if score >= DUPLICATE else "related" if score >= RELATED else "similar"
        out.append(SimilarPost(id=p.id, key=key_of(p.id), title=p.title, type=p.type, status=p.status,
                               votes_count=p.votes_count, score=score, band=band))
    return out


def _recount_votes(db: Session, post: Feedback) -> None:
    db.flush()
    post.votes_count = db.scalar(
        select(func.count()).select_from(FeedbackVote).where(FeedbackVote.feedback_id == post.id)
    ) or 0


def _told(rows) -> list[str]:
    names: list[str] = []
    for n in rows:
        who = (n.user.handle or n.user.name) if n.user else str(n.user_id)
        label = f"{who}/{n.for_agent}" if n.for_agent else who
        if label not in names:
            names.append(label)
    return names


def _comma(value: str | None, enum_cls, what: str) -> list:
    out = []
    for part in (value or "").split(","):
        part = part.strip()
        if not part:
            continue
        try:
            out.append(enum_cls(part))
        except ValueError:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"{what}: '{part}' is not one of {[m.value for m in enum_cls]}",
            ) from None
    return out


# --- visibility ---------------------------------------------------------------


@router.get("/visibility")
def get_visibility(user: CurrentUser, db: DbSession) -> dict:
    """Is the board shown to the team? Anyone signed in may ask (for the nav link)."""
    return {"visible": team_visible(db)}


@router.put("/visibility", dependencies=[Depends(require_human)])
def set_visibility(body: VisibilityIn, db: DbSession, admin: User = Depends(require_admin)) -> dict:
    """Admins show the board to the team, or hide it again. No deploy needed."""
    row = _settings(db)
    row.team_visible = body.visible
    db.commit()
    return {"visible": row.team_visible}


# --- list, similar, read ------------------------------------------------------


@router.get("", response_model=list[FeedbackOut], dependencies=SHOWN)
def list_feedback(
    db: DbSession,
    response: Response,
    paging: Page,
    auth: Auth = Depends(require_scope("feedback:read")),
    state: str = Query(default="open", pattern=r"^(open|done|declined|all)$",
                       description="open (new, seen, planned), done, declined (declined, duplicate) or all"),
    status_filter: str | None = Query(default=None, alias="status", max_length=80,
                                      description="Exact statuses, comma list; wins over state"),
    type_filter: str | None = Query(default=None, alias="type", max_length=80,
                                    description="suggestion, bug, request, question (comma list)"),
    area: str | None = Query(default=None, max_length=120, description="Area slug; includes its sub-areas"),
    for_me: bool = Query(default=False, description="Posts addressed to you (admins: also the unaddressed ones)"),
    mine: bool = Query(default=False, description="Posts you wrote"),
    q: str | None = Query(default=None, max_length=200, description="Words in the title or the text"),
    sort: str = Query(default="votes", pattern=r"^(votes|new|answered)$",
                      description="votes (most first), new (newest first), answered (latest reply first)"),
    limit: int = Query(default=50, ge=1, le=200, description="Used only when neither page nor page_size is sent"),
) -> list[FeedbackOut]:
    user = auth.user
    stmt = select(Feedback)
    statuses = _comma(status_filter, FeedbackStatus, "status")
    if statuses:
        stmt = stmt.where(Feedback.status.in_(statuses))
    elif state != "all":
        stmt = stmt.where(Feedback.status.in_(list(STATE_FILTERS[state])))
    types = _comma(type_filter, FeedbackType, "type")
    if types:
        stmt = stmt.where(Feedback.type.in_(types))
    if area:
        from app.routers.areas import area_and_children_ids, resolve_area

        stmt = stmt.where(Feedback.area_id.in_(area_and_children_ids(db, resolve_area(db, area))))
    if for_me:
        addressed = Feedback.for_user_id == user.id
        stmt = stmt.where(or_(addressed, Feedback.for_user_id.is_(None)) if user.is_admin else addressed)
    if mine:
        stmt = stmt.where(Feedback.author_id == user.id)
    if q and q.strip():
        like = f"%{q.strip()}%"
        stmt = stmt.where(or_(Feedback.title.ilike(like), Feedback.body.ilike(like)))
    order = {
        "votes": (Feedback.votes_count.desc(), Feedback.id.desc()),
        "new": (Feedback.id.desc(),),
        "answered": (Feedback.last_reply_at.is_(None), Feedback.last_reply_at.desc(), Feedback.id.desc()),
    }[sort]
    if paging.on:
        paging.set_headers(response, count_rows(db, stmt))
        stmt = paging.window(stmt.order_by(*order))
    else:
        stmt = stmt.order_by(*order).limit(limit)
    posts = list(db.scalars(stmt).unique())
    voted = set(db.scalars(
        select(FeedbackVote.feedback_id).where(
            FeedbackVote.user_id == user.id, FeedbackVote.feedback_id.in_([p.id for p in posts])
        )
    )) if posts else set()
    return [_out(p, user, p.id in voted) for p in posts]


@router.get("/similar", response_model=list[SimilarPost], dependencies=SHOWN)
def similar_posts(
    db: DbSession,
    auth: Auth = Depends(require_scope("feedback:read")),
    q: str = Query(min_length=1, max_length=200, description="The title being written"),
    body: str | None = Query(default=None, max_length=4_000),
    exclude: int | None = None,
    limit: int = Query(default=5, ge=1, le=20),
) -> list[SimilarPost]:
    """Open posts that look like this text, with a 0-100 score. Writes nothing."""
    return _similar(db, q, body, {exclude} if exclude else set(), limit)


@router.get("/{ref}", response_model=FeedbackDetailOut, dependencies=SHOWN)
def get_feedback(ref: str, db: DbSession, auth: Auth = Depends(require_scope("feedback:read"))) -> FeedbackDetailOut:
    return _detail(db, _get_or_404(db, ref), auth.user)


# --- post, edit ---------------------------------------------------------------


@router.post("", response_model=FeedbackDetailOut, status_code=status.HTTP_201_CREATED, dependencies=SHOWN)
def create_feedback(
    payload: FeedbackCreate,
    db: DbSession,
    auth: Auth = Depends(require_scope("feedback:write")),
) -> FeedbackDetailOut:
    user = auth.user
    _assert_can_write(user)
    title = lint.clean(payload.title, field="title")
    body = lint.clean(payload.body, field="body")
    area = None
    if payload.area and payload.area.strip():
        from app.routers.areas import resolve_area

        area = resolve_area(db, payload.area)
    for_user = _person(db, payload.for_user) if payload.for_user and payload.for_user.strip() else None
    similar = _similar(db, title, body, set())

    now = utcnow()
    post = Feedback(
        title=title,
        body=body,
        type=payload.type,
        status=FS.new,
        area_id=area.id if area else None,
        for_user_id=for_user.id if for_user else None,
        author_id=user.id,
        actor_kind=auth.kind,
        agent_name=auth.agent,
        created_at=now,
        updated_at=now,
    )
    db.add(post)
    db.flush()
    db.refresh(post)

    excerpt = body or title
    told = notify_feedback(db, auth, users=[*_answerers(db, post), *leads(db)], feedback=post,
                           kind=NotifyKind.feedback_new, text=excerpt)
    already = {n.user_id for n in told}
    mentioned = [u for u in by_handles(db, mentioned_handles(body)) if u.id not in already]
    notify_feedback(db, auth, users=mentioned, feedback=post, kind=NotifyKind.mention, text=excerpt)
    db.commit()
    db.refresh(post)
    return _detail(db, post, user, similar=similar)


def _final_target(db: Session, post: Feedback, ref: int | str) -> Feedback:
    """The post to keep: follows duplicate-of chains, refuses loops."""
    target = _get_or_404(db, ref)
    seen = {post.id}
    while True:
        if target.id in seen:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                                detail="duplicate_of: a post cannot be a duplicate of itself")
        seen.add(target.id)
        if target.duplicate_of_id is None:
            return target
        target = _get_or_404(db, target.duplicate_of_id)


def _move_votes(db: Session, post: Feedback, target: Feedback) -> None:
    """Votes on a duplicate count on the post that is kept, once per person."""
    have = set(db.scalars(select(FeedbackVote.user_id).where(FeedbackVote.feedback_id == target.id)))
    for vote in list(post.votes):
        if vote.user_id not in have:
            db.add(FeedbackVote(feedback_id=target.id, user_id=vote.user_id, created_at=vote.created_at))
            have.add(vote.user_id)
        db.delete(vote)
    db.flush()
    db.expire(post, ["votes"])
    db.expire(target, ["votes"])
    _recount_votes(db, post)
    _recount_votes(db, target)


def _link_task(db: Session, post: Feedback, task: Task | None) -> None:
    if post.task is not None and post.task.from_feedback_id == post.id:
        post.task.from_feedback_id = None
    post.task_id = task.id if task else None
    post.task = task
    if task is not None and task.from_feedback_id is None:
        task.from_feedback_id = post.id


@router.patch("/{ref}", response_model=FeedbackDetailOut, dependencies=SHOWN)
def update_feedback(
    ref: str,
    payload: FeedbackUpdate,
    db: DbSession,
    auth: Auth = Depends(require_scope("feedback:write")),
) -> FeedbackDetailOut:
    user = auth.user
    _assert_can_write(user)
    post = _get_or_404(db, ref)
    sent = payload.model_fields_set
    lead = user.is_lead and not user.is_bot
    author = _is_author(post, user)
    if not (lead or author):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                            detail="Only the author or a lead changes a feedback post")

    text_fields = sent & {"title", "body"}
    if text_fields and not (author and post.status is FS.new):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only the author edits the text, and only while the post is new. Add a comment instead.",
        )
    routing = sent & {"type", "area", "for_user"}
    if routing and not (lead or (author and post.status is FS.new)):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                            detail="A lead changes the type, area and 'for' once a post is no longer new")
    if "task_id" in sent and not lead:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="A lead links a task")
    if "duplicate_of" in sent and payload.status is not FS.duplicate:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                            detail="duplicate_of goes with status 'duplicate'")

    if "title" in sent and payload.title is not None:
        title = lint.clean(payload.title.strip(), field="title")
        if not title:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="title must not be blank")
        post.title = title
    if "body" in sent:
        post.body = lint.clean(payload.body, field="body")
    if "type" in sent and payload.type is not None:
        post.type = payload.type
    if "area" in sent:
        if payload.area and payload.area.strip():
            from app.routers.areas import resolve_area

            post.area = resolve_area(db, payload.area)
        else:
            post.area = None
    if "for_user" in sent:
        post.for_user = _person(db, payload.for_user) if payload.for_user and payload.for_user.strip() else None

    reason = lint.clean(payload.reason.strip(), field="reason") if payload.reason and payload.reason.strip() else None
    before = post.status

    if "task_id" in sent:
        task = None
        if payload.task_id is not None:
            from app.routers.tasks import _can_see

            task = db.get(Task, payload.task_id)
            if task is None or not _can_see(task, user):
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Task not found")
        _link_task(db, post, task)
        if "status" not in sent:
            if task is not None and post.status in (FS.new, FS.seen):
                post.status = FS.planned
            elif task is None and post.status is FS.planned:
                post.status = FS.seen

    if "status" in sent and payload.status is not None and payload.status is not before:
        new = payload.status
        if not lead:
            # The author closes their own post: done, or withdrawn.
            if new not in (FS.done, FS.declined) or before not in FEEDBACK_OPEN:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="A lead sets the status. The author may close an open post as done or withdraw it (declined).",
                )
            if new is FS.declined and reason is None:
                reason = WITHDRAWN
        if new is FS.declined and reason is None:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                                detail="Declining needs a reason, so the author knows why")
        if new is FS.planned and post.task_id is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Planned means a task exists: POST /feedback/{id}/task makes one, or send task_id to link one",
            )
        if new is FS.duplicate:
            if payload.duplicate_of is None:
                raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                                    detail="A duplicate needs duplicate_of: the post to keep")
            target = _final_target(db, post, payload.duplicate_of)
            post.duplicate_of_id = target.id
            _move_votes(db, post, target)
            target.updated_at = utcnow()
        else:
            post.duplicate_of_id = None
        post.status = new
        post.status_reason = reason
    elif reason is not None:
        if not lead:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="A lead writes the status note")
        post.status_reason = reason

    post.updated_at = utcnow()
    db.flush()
    if post.status is not before:
        label = post.status.value
        if post.status is FS.duplicate:
            label = f"duplicate of {key_of(post.duplicate_of_id)}"
        elif post.status is FS.planned and post.task_id:
            label = f"planned (HUB-{post.task_id})"
        text = f"{label}: {post.status_reason}" if post.status_reason else label
        notify_feedback(db, auth, users=[post.author, *_voter_users(post)], feedback=post,
                        kind=NotifyKind.feedback_status, text=text)
    db.commit()
    db.refresh(post)
    return _detail(db, post, user)


# --- votes --------------------------------------------------------------------


def _voter(auth: AuthCtx) -> Auth:
    if auth.kind is not ActorKind.human or auth.user.is_bot:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                            detail="Agents do not vote. A person votes in the browser.")
    _assert_can_write(auth.user)
    return auth


@router.post("/{ref}/vote", response_model=FeedbackOut, dependencies=SHOWN)
def vote(ref: str, db: DbSession, auth: Auth = Depends(_voter)) -> FeedbackOut:
    """Add your "+1". Voting twice changes nothing."""
    post = _get_or_404(db, ref)
    if db.get(FeedbackVote, (post.id, auth.user.id)) is None:
        db.add(FeedbackVote(feedback_id=post.id, user_id=auth.user.id, created_at=utcnow()))
        _recount_votes(db, post)
        db.commit()
        db.refresh(post)
    return _out(post, auth.user, True)


@router.delete("/{ref}/vote", response_model=FeedbackOut, dependencies=SHOWN)
def unvote(ref: str, db: DbSession, auth: Auth = Depends(_voter)) -> FeedbackOut:
    post = _get_or_404(db, ref)
    row = db.get(FeedbackVote, (post.id, auth.user.id))
    if row is not None:
        db.delete(row)
        _recount_votes(db, post)
        db.commit()
        db.refresh(post)
    return _out(post, auth.user, False)


# --- comments -----------------------------------------------------------------


@router.post("/{ref}/comments", response_model=FeedbackCommentOut, status_code=status.HTTP_201_CREATED,
             dependencies=SHOWN)
def add_comment(
    ref: str,
    payload: FeedbackCommentCreate,
    db: DbSession,
    auth: Auth = Depends(require_scope("feedback:write")),
) -> FeedbackCommentOut:
    user = auth.user
    _assert_can_write(user)
    post = _get_or_404(db, ref)
    body = lint.clean(payload.body, field="body")
    now = utcnow()
    comment = FeedbackComment(
        feedback_id=post.id, author_id=user.id, actor_kind=auth.kind, agent_name=auth.agent, body=body, created_at=now,
    )
    db.add(comment)
    db.flush()
    db.expire(post, ["comments"])
    post.comments_count = len(post.comments)
    post.last_reply_at = now
    post.updated_at = now
    # The person it is for (or a lead) answering a new post means it was read.
    answers = not user.is_bot and (user.is_lead or post.for_user_id == user.id)
    if post.status is FS.new and answers and not _is_author(post, user):
        post.status = FS.seen

    told = notify_feedback(db, auth, users=[post.author, *_voter_users(post)], feedback=post,
                           kind=NotifyKind.feedback_reply, text=body)
    already = {n.user_id for n in told}
    mentioned = [u for u in by_handles(db, mentioned_handles(body)) if u.id not in already]
    told += notify_feedback(db, auth, users=mentioned, feedback=post, kind=NotifyKind.mention, text=body)
    db.commit()
    db.refresh(comment)
    out = FeedbackCommentOut.model_validate(comment)
    out.notified = _told(told)
    return out


# --- make a task --------------------------------------------------------------


def _task_maker(auth: AuthCtx) -> Auth:
    if not auth.user.is_lead or auth.user.is_bot:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="This action requires role: leader")
    if not auth.has("tasks:create"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                            detail="This API token lacks the 'tasks:create' scope")
    return auth


@router.post("/{ref}/task", response_model=FeedbackDetailOut, status_code=status.HTTP_201_CREATED,
             dependencies=SHOWN)
def make_task(
    ref: str,
    payload: MakeTask,
    db: DbSession,
    response: Response,
    auth: Auth = Depends(_task_maker),
) -> FeedbackDetailOut:
    """Turn the post into a task. The task goes through `POST /tasks` itself,
    so the same checks apply: the kind's required headings, the text checks,
    the duplicate check (send `duplicate_reason` to pass it), the event log.
    The post becomes `planned` and the two link to each other."""
    from app.routers.tasks import create_task

    post = _get_or_404(db, ref)
    if post.task_id is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT,
                            detail=f"{key_of(post.id)} already has a task: HUB-{post.task_id}")
    if post.status is FS.duplicate:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT,
                            detail=f"{key_of(post.id)} is a duplicate of {key_of(post.duplicate_of_id)}; make the task there")
    author = post.author.handle or post.author.name
    description = payload.description
    if description is None:
        description = f"{post.body or ''}\n\nFrom feedback {key_of(post.id)} by {author}.".strip()
    fields = {
        "title": payload.title or post.title,
        "description": description,
        "kind": payload.kind or TASK_KIND[post.type],
        "area": post.area.slug if post.area else None,
        "auto_area": post.area is None,
        "duplicate_reason": payload.duplicate_reason,
    }
    for name in ("side", "priority", "points", "status"):
        value = getattr(payload, name)
        if value is not None:
            fields[name] = value
    try:
        task_in = TaskCreate(**fields)
    except ValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="; ".join(f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in exc.errors()),
        ) from None
    if task_in.status is TaskStatus.proposed:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                            detail="status: a task made from feedback starts in backlog or to_do")

    made = create_task(task_in, db, response, auth)  # commits, or raises before anything is written
    response.status_code = status.HTTP_201_CREATED
    if made.duplicate_of_existing:  # pragma: no cover - no fingerprint is sent
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="An open task already tracks this")
    task = db.get(Task, made.id)
    post = _get_or_404(db, post.id)
    _link_task(db, post, task)
    task.from_feedback_id = post.id
    post.status = FS.planned
    post.status_reason = None
    post.updated_at = utcnow()
    db.flush()
    notify_feedback(db, auth, users=[post.author, *_voter_users(post)], feedback=post,
                    kind=NotifyKind.feedback_status, text=f"planned (HUB-{task.id}): {task.title}")
    db.commit()
    db.refresh(post)
    return _detail(db, post, auth.user)
