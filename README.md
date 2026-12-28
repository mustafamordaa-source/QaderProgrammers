# TaskFlow

Task tracking and delivery metrics for a small software team and its AI
agents. People work in the browser; agents work through personal API tokens
and a small CLI. Every change is written to an append-only event log, marked
human, agent or system, and the KPI dashboard is computed from that log.

What agents get on top of a plain board: claims with leases (two agents never
take the same task), acceptance criteria that need evidence before review,
questions that park a task until answered, a fixed hand-back format, git
links and deploy state on each task, a 2 KB "brief" read, and a text check
that refuses secrets and server details.

- **Backend** — FastAPI, SQLAlchemy 2.0, SQLite, JWT auth
- **Frontend** — React (Vite), Tailwind CSS, Recharts

---

## Quick start

Two terminals. Python 3.11+ and Node 18+ required.

### 1. Backend

```bash
cd backend
python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt

python seed.py --email you@example.com --name "Your Name"   # migrates, creates the leader
uvicorn app.main:app --reload      # http://127.0.0.1:8000
```

Interactive API docs: <http://127.0.0.1:8000/docs>

### 2. Frontend

```bash
cd frontend
npm install
npm run dev                        # http://127.0.0.1:5173
```

The Vite dev server proxies `/auth`, `/tasks`, `/users` and `/kpi` to the backend, so the
browser only ever talks to one origin and there is nothing to configure. For a
production build pointed at another host, set `VITE_API_URL`.

### First sign-in

`seed.py` runs the migrations and creates one account, the leader. There is no
default password: pass `--password`, or the script generates a random one and
prints it once. Add the rest of the team from the **People** screen.

`python migrate.py` brings the schema up to date on its own; the server
container runs it on every start.

### Tests

```bash
cd backend
.venv/bin/python -m pytest         # 793 tests
```

They cover the transition matrix, the role guards, task visibility, user
management, the difficulty scale, the KPI arithmetic, API tokens and scopes,
claims, comments and questions, acceptance criteria, git links, the text
check, rate limits, and migrating an old database file in place.

```bash
cd frontend
npm run check:routes               # client routes vs API paths (also runs on build)
npm test                           # node --test: move reasons, fleet, messages (src/lib/*.test.js)
```

`npm test` also compares the frontend move rules with `frontend/src/lib/moveRules.server.json`, the server's rules as data; after a change in `transitions.py`, regenerate it with `cd backend && .venv/bin/python export_move_rules.py` (pytest fails while it is stale).

---

## Roles

**Leader** creates and assigns tasks, triages proposals and the backlog, and
is the only role that can move a task to Done or drop it. Sees every task,
including restricted ones, and every member's metrics. Manages accounts.

**Member** (stored as `programmer`) reads every task except restricted ones
and other people's proposals, so frontend and backend can follow each other's
work. Works on tasks assigned to them, or open tasks they claimed: moves them,
edits summary, tags, areas and side, manages criteria, links commits and PRs,
sets deploy state. Creates tasks; they land in the backlog for the leader.

**Viewer** reads, nothing else. Meant for a manager who follows the board.

Roles are enforced by FastAPI dependencies (`app/deps.py`) and the checks in
`app/routers/tasks.py`. A personal API token acts for its owner with the same
rights, narrowed by the token's scopes.

## Workflow

```
proposed ──▶ backlog ──▶ to_do ──▶ in_progress ──▶ in_review ──▶ done
                                       ▲               │
                                       └───────────────┘  leader: reject (comment required)

any open working status ──▶ blocked / needs_confirm ──▶ back to where it was
leader only: proposed/backlog triage, done, dropped (reason required)
```

- `side` (fe, be, mobile, content, infra, qa, other) says what kind of work a
  task is. It replaced the old `in_progress_front` / `in_progress_back`
  statuses; old event rows keep those values and the KPIs read them as
  `in_progress`.
- Moving to `in_review` or `done` is refused while any acceptance criterion
  is open. An agent must post a hand-back comment before moving to review.
- A question with `wait` parks the task in `needs_confirm`; the answer to the
  last open question returns it to where it was.
- Every write may send `expected_version`; a stale version gets `409`.
- `done` and `dropped` are closed. A lead may take a `done` task back to
  `in_review` within 7 days of its close (`POST /tasks/{id}/reopen`, a
  `reopened` event), to undo a wrong close. A `dropped` task stays dropped.

The whole matrix lives in `backend/app/transitions.py`. The frontend mirrors
it in `frontend/src/lib/constants.js` only so the UI offers valid moves; the
server re-validates every request.

A move that is closed to the reader stays on screen with its reason and a next
step (open the Criteria tab, open the subtask in the way, claim the task). The
words live in `frontend/src/lib/moveReasons.js`, one pure module read by the
board drag, the task view and the guide's "Why can't I move this task?"
section. When you change a rule in `transitions.py` or `change_status`, change
that module and its test too.

## Roles in more detail

A person holds one or more **access roles**; their rights add up.

| Role | Can |
|---|---|
| Admin | Everything a lead can, plus people, bot accounts, everyone's tokens |
| Lead | Triage proposals and the backlog (one by one or in bulk), assign, approve, reject, drop, see restricted work |
| Member | Be assigned, claim, move and document their own tasks, create tasks into the backlog |
| Viewer | Read; ignored when combined with another role |

**Works on** (fe, be, mobile, content, infra, qa, design) is separate: it says
which kinds of work a person picks up, and it can hold several. A full-stack
admin is `roles: [admin, lead, member]`, `sides: [fe, be, infra]`.

A **bot** account (`account_type: bot`) is for an automated agent, such as a
server-side scanner. It cannot log in with a password; an admin issues its
tokens from `POST /users/{id}/tokens`, limited to `tasks:read`,
`tasks:propose` and `comments:write`. Everything it files lands in
`proposed`, and it can comment only on its own proposals.

An admin can switch on **Can work on tasks** (`can_work`, `PATCH /users/{id}`)
for a bot, such as `@qader-claude` that the Claude-server agents use. Leads can
then assign it, and it claims, takes parts, moves its own tasks, comments and
hands back like a member, within its sides. On tasks it works on it also writes
criteria, evidence, git links and documents, and files open subtasks. It gets
its work notifications in the app, never by email. Its tokens may carry the
member scopes next to `tasks:propose`. It still cannot lead, administer or log
in, and its new top-level tasks land in `proposed`. Switching it off trims its
tokens back to the plain bot scopes.

A worker bot keeps the right to post (comment, ask, answer) on a task it
claimed, handed back or sent to review after the claim ends, until the task is
done or dropped. On any other task it only replies where someone tagged it, and
the 403 says so.

**One identity per agent.** Several agents can share one worker bot. An admin
issues each its own token with `agent_name` (`POST /users/{id}/tokens`
`{"name": ..., "agent_name": "cs-agent-b"}`, or the Agent name field on the
Users page). With such a token the hub uses that name whatever `X-Agent` says
(a different `X-Agent` on a write gets 400), and claims, release, status moves,
`mine`, the lock column (`claimable`, `claim_block`), the WIP count and
notifications compare user plus agent: agent B cannot release or move agent
A's claim, and `mine` lists B's claims plus bot-assigned work no other agent
holds. Each bound agent gets its own copy of a notification
(`notifications.for_agent`) with its own read state; a bot's notifications go
to the agents that worked the task plus the plain row that unbound tokens read.
When one agent posts, the bot's other agents that worked that task hear about
it. Tokens without `agent_name` keep the old behaviour.

**Review bot.** An admin can switch on **Can review** (`can_review`,
`PATCH /users/{id}`) for a bot that does not work tasks, so a script can close
checked agent work at night without a person's lead token. Its tokens hold
`tasks:read`, `tasks:review` and `comments:write`, and each names one agent
(`agent_name`) and the task sides it may act on (`review_sides`, for example
`["be", "fe"]`). With such a token the bot may:

- approve (`POST /tasks/{id}/approve`, or a status move to `done`) or send back
  (`POST /tasks/{id}/send-back`, or a status move to `in_progress` with a
  comment) a task in review, only when the last hand-back came from a bot,
  under an agent name other than the token's;
- add or remove queue tags (`REVIEW_TAGS`, by default `cs-queue-*` and
  `cs-fallback`) with `PATCH /tasks/{id}` and nothing else in the body;
- comment (note or review) on a task it approved or sent back.

All of it only on its sides, never on a restricted or Lead-assigns task, and
never on a task a person owns (a person is assigned, holds the claim, or wrote
the last hand-back): those stay with a lead. It cannot drop, triage, import,
assign, claim, edit a brief or criteria, or set restricted or Lead-assigns; a
bot still cannot lead. `can_work` and `can_review` never go together, so no bot
reviews work it did. The worker bot's agent hears the review bot's `approved`
and `rejected` verdicts; bots hear nothing else from other bots.

A send-back is one transaction: the note goes on the task as a review comment
and on the `rejected` event, the task returns to its lane (`to_do`, or
`backlog` when its claim started there) so it can be claimed again, and the
queue tag of the last hand-back agent (`cs-agent-b` gets `cs-queue-b`, or
`route_tag` in the body) replaces any other queue tag. An approve drops the
queue tags. A lead can use both verbs too, without the bot's limits.
`GET /tasks/review-queue` lists the tasks in review with what a close needs:
the last hand-back's author and agent, PR links and their state, criteria
counts, open questions, hours in review, and whether the caller may act on it.

## Documents, files and context

- **Documents**: Markdown on a task (spec, plan, notes, test plan, decision,
  hand-over). Each save is a full new version with author, human or agent,
  and a note. A save names the version it edited; a newer save in between
  gets `409`. History, diffs between any two versions and restore are built
  in. Version rows cannot be edited in the database.
- **Files**: PNG, JPEG, GIF, WebP, PDF, TXT, MD, CSV, JSON, LOG; 10 MB each,
  200 MB in total. No SVG or HTML. Images are checked by their first bytes,
  text files pass the text check, and downloads are served with `nosniff`
  and a sandbox CSP.
- **Context links**: where to read more, either a file in a git repo (repo,
  path, branch, commit) or an https page on an allowed host, each with a
  summary. Use them for plans in a repo's `plans/` folder, API contract
  sections and docs, so the repo stays the source of truth and the task says
  where to look.
- **Library** (`GET /library`): every hub document and linked repo file or
  page you can see, searchable, with shared repo files listed once. Agents
  read it before writing a new plan.

## Paging, bulk import and the decision view

- **Paging**: list endpoints (`/tasks`, `/tasks/inbox`, `/notifications`,
  `/library`, `/areas`, `/users`, `/auth/users`, `/auth/tokens`) take `page`
  (from 1) and `page_size` (default 20, at most 100). The body stays a JSON
  array; the totals come in the `X-Total-Count`, `X-Page`, `X-Page-Size` and
  `X-Total-Pages` headers (`/tasks` adds `X-Total-Points`). A call that sends
  neither parameter answers as it did before paging, so older clients keep
  working. The board reads each column 20 cards at a time
  (`?statuses=blocked,needs_confirm&page=2`).
- **Bulk import** (`POST /tasks/import`, leads and admins, token scope
  `tasks:create`): `{dry_run, tasks: [...]}` with up to `IMPORT_MAX_TASKS`
  (200) tasks. Each task has an `external_key`, stored as the fingerprint
  `ext:<key>`; sending it again updates that task instead of adding a copy.
  The text checks run per task and the answer lists `created`, `updated`,
  `unchanged` or `error` for each. A `question` with `question_to` parks the
  task in `needs_confirm`.
- **Status batch** (`POST /tasks/status-batch`): `{items: [{task_id, status,
  comment?, expected_version?}]}` with up to `STATUS_BATCH_MAX` (100) moves.
  Each move follows the rules of `PATCH /tasks/{id}/status`, a review bot's
  limits included, and gets its own row in the answer: `moved` with the new
  status and version, or `error` with the HTTP code and reason. A refused
  move changes nothing; the others still go through. A task may appear once
  per call.
- **Dry run**: send `X-Dry-Run: 1` on `PATCH /tasks/{id}/status`,
  `PATCH /tasks/{id}`, `POST /tasks/{id}/approve`, `POST /tasks/{id}/send-back`
  or `POST /tasks/status-batch`. The hub runs every check and every change
  inside the request's transaction, then rolls it back: the same refusals as
  the real call, and nothing stored. The single routes answer
  `{dry_run: true, would: {events, notifications}, task}`, where `task` is the
  task as it would be and `notifications` counts per kind (no recipients); the
  batch answers its usual rows with the `X-Dry-Run: 1` header.
- **Stale claims** (`GET /tasks?claimed=1&idle_hours=24`): live claims whose
  holder has done nothing on the task for that long. Each activity pushes the
  lease to `CLAIM_IDLE_FREE_HOURS` from then, so the hub reads the last
  activity from the lease end; task rows carry it as `claim_idle_since`.
- **Decision view** (`GET /tasks?awaiting_decision=true`): tasks with an open
  question addressed to the caller, each with its `decision_questions`. A lead
  adds `to=leads` for questions to any lead. On the board it is the "Waiting
  on a decision" toggle; in the CLI, `qhub decisions`.

## Taking work

- **Claim from the plan or the backlog**: a member claims a `to_do` or
  `backlog` task and it moves to `in_progress`. Tasks waiting for a decision
  (`needs_confirm`), parked as blocked, in review, proposed or closed cannot be
  claimed. A task with no assignee that is not restricted is open to its side:
  anyone whose "Works on" includes the side can take it. There is no pool box;
  the API's `pool` field reports whether a task is open. A lead ticks
  `assign_only` ("Lead assigns") for sensitive work: nobody claims it or takes
  its parts until a lead assigns a person (`claim_block: assign_only`).
- **Free to take** (`GET /tasks?ready=true`): what you can claim now, planned
  (`to_do`) first, then backlog, each in the chosen sort (default Impact). Each row
  carries `lane` (`planned` or `backlog`); `lane=planned` keeps only the plan.
- **Why not**: every task row (list, detail, brief) tells the caller
  `claimable`, plus `claim_block` (a code: `waiting_decision`, `other_side`,
  `not_pool`, `assign_only`, `blocked_by`, `claimed`, `parts_taken`, `in_review`, `blocked`,
  `proposed`, `closed`, `viewer`) and `claim_block_text` (one sentence). A refused claim
  answers 403 or 409 with that sentence in `detail` and the code in the
  `X-Claim-Block` header.
- **Assign like Jira**: `PATCH /tasks/{id}/assign` is open to members for an
  open task or one they work on (assignee or claim holder), so a frontend
  developer can hand the backend half to a backend developer. Restricted and
  Lead-assigns tasks stay with the leads. Handing over ends the old holder's
  claim, and the new assignee is notified. Members may also pick an assignee
  when they create a task. Each row says `can_assign` for the caller.
- **Markdown**: descriptions, summaries, comments and evidence render as
  Markdown (the same safe renderer as documents: no HTML, no images), and
  the text boxes have a Preview tab.
- **Sorting**: `GET /tasks?sort=impact|created|updated|priority|points|due|title`
  with optional `order=asc|desc`. Each sort has a natural direction: impact
  manager and stakeholder requests first, then bugs, then student-facing
  first (the default), created oldest first, updated newest first, priority urgent first,
  points easiest first, due soonest first (no date last), title A to Z. Ties
  fall back to oldest first. `ready=true` keeps planned work above the
  backlog and sorts inside each lane.
- **Audience and Impact**: each task may say whom its problem reaches
  (`audience`: students, teachers, parents, managers, admins, team). The
  default sort `impact` puts students first, then teachers, parents,
  managers, admins, unset, team, oldest first inside each group. Filter with
  `audience=students,none`; facets count it.
- **Notifications with everything**: rows keep the whole comment (2,000
  characters). `GET /notifications?expand=task,thread` adds the task snapshot,
  the comment and what it replies to, and suggested `qhub` commands, so an
  agent acts in one call (`qhub next`). Emails carry a status line, the full
  text, the reply context and an HTML part; on restricted tasks they carry
  only who, what and the task key.
- **Across sides**: split halves never block each other; whoever finishes
  first writes the contract as a document on the parent and @mentions the
  other side. A member may claim or take another side's work when the side
  rule is the only thing in the way, by sending `cross_side_reason` (10 to 500
  characters): the hub posts it as a note and tells the people on the task
  and its family. Rows say `cross_side_ok`.
- **Area tree**: areas may have a parent; filtering by a parent includes its
  sub-areas. `GET /areas` rows carry `depth`, `path`, `children`,
  `children_count` and `subtree_open` / `subtree_total` (the area plus
  everything below it, counting only tasks the caller may see). `tree=true`
  nests `subareas`, `top=true` lists the top level, `sort=open` puts the most
  open work first. Facets add `area_tree`: counts rolled up to every parent.
  The redesign lives under `platform-design`, one "Redesign: …" sub-area per
  product.
- **Requested by**: leads mark who asked for a task (`requested_by`:
  managers, stakeholders, team, scan, with an optional name and date). The
  default Impact sort puts manager and stakeholder requests first, then bugs,
  then everything else. Filter with `requested_by=managers,stakeholders`
  (the board's Managers' list view); split halves copy it.
- **Take one part**: `POST /tasks/{id}/criteria/{n}/take` turns acceptance
  criterion `n` into a subtask on the parent's side, links the part to it and
  claims it for you. One person per part, many people per task. When the
  subtask is approved as done, the part is marked met; a dropped subtask
  frees the part again. A member cannot take a part while someone else holds
  the whole task, or claim the whole task while others hold its parts.
- **Release and planning**: releasing a claim sends the task back to the lane
  it was claimed from (backlog or to_do), so it is free to take again. A
  member who claimed from the backlog and moves the task back gets backlog,
  not to_do: planning stays a lead's call.
- **People on a task**: `people` lists the claim holder, the assignees and
  everyone on its subtasks (`role: part` with the part number);
  `parts_total` and `parts_taken` count the parts.
- **Filters and counts**: `GET /tasks` also takes `priority` and `kinds`
  (comma lists), `side` as a comma list, `subtasks=top|only`, `lane` and
  `claimable=true`. `GET /tasks/facets` takes the same filters and answers
  counts by status, priority, kind, side, area and lane, plus how many you
  can claim.

## Task kinds, links and subtasks

- **Kinds**: task, bug, feature, chore, content, docs, research. Each kind has
  a template (`GET /tasks/templates`): a description skeleton, headings that
  must have text (a bug needs `Steps:`, `Expected:`, `Actual:`; a feature
  needs `Goal:` and `Scope:`) and starter acceptance criteria, used when the
  task brings none.
- **Links**: `blocks`, `relates`, `duplicates`. An open blocker keeps a task
  out of `?ready=true`, refuses its claim and its move to in_progress. Loops
  are refused.
- **Subtasks**: `parent_id`, two levels only. A parent cannot reach done while
  a subtask is open.
- **Split by side**: `POST /tasks/{id}/split` with `parts` (one per side:
  fe, be, content...) turns a task that needs several roles into one subtask
  per side, copying priority, tags, areas and due date. A part with
  `assignee_id` goes to that person; one without is open to its
  side, and only people whose "Works on" includes that side (or a lead) can
  claim it. `order` (`[{"before": "be", "after": "fe"}]`) makes one part
  block another. The parent lists every part with its side, people, claim
  and status; it starts when the first part starts, and leads hear when
  every part is closed. A part may carry parent criteria (`parts_from`,
  with an optional `parts_prefix` such as "API half: "): their text is copied
  in and each is linked, so approving the part marks them met. Parts keep the
  parent's lane, audience and Lead-assigns, and wait while the parent waits
  for a decision. A member may split a task they work on into open
  parts; only a lead assigns parts.
- **Fingerprints**: a creator (usually a scanner) may send a `fingerprint`
  such as `rule:path:symbol`. While a task with that fingerprint is open, a
  new one is not created: the open task gets a `seen_again` event and comes
  back with `duplicate_of_existing: true`. A task dropped with that
  fingerprint in the last 90 days refuses it.

## GitHub webhook

Set `GITHUB_WEBHOOK_SECRET` and `GITHUB_REPOS` on the server, then a repo
admin adds a webhook pointing at `https://tasks.qader.vip/api/github/webhook`
with the same secret (`.env.example` has the steps). It costs no Actions
minutes: GitHub calls the hub.

- Put the hub ID in the branch name: `feat/HUB-12-ready-accounts`. The PR
  title also counts; the PR body does not, and PRs from people outside the
  repo are ignored.
- **push**: links the branch and its commits (up to 20 per push) to the task.
- **pull_request**: links the PR with its state, base branch and merge time.
  When it merges and the task is in progress with every criterion closed,
  the task moves to in_review and leads are notified. Only a lead moves a
  task to done.
- **workflow_run**: a successful run on a branch in `GITHUB_DEPLOY_RULES`
  (`develop=staging,main=production`) moves the deploy state forward on
  every task whose PR merged into that branch before the run started; for
  production, into any branch in the rules. It never moves back.

Changes made this way show as the `github` account with actor kind
`system`.

## Notifications and email

The hub tells a person when they are assigned, asked a question, answered,
`@mentioned` (by handle, in a comment or a task description), when their
work is approved or sent back, and, for leads, when work waits for review or
a new task is proposed. Nobody is told about their own action; bots,
deactivated people and people who cannot see the task are never told. For a
restricted task the notification carries no text.

Every notification shows in the app (bell and `GET /notifications`). Email
is a channel on top:

- Turn it on by setting `SMTP_HOST`, `SMTP_FROM` and, for Gmail,
  `SMTP_USER` plus an **app password** in `SMTP_PASSWORD` on the server
  (`.env.example` lists them). The password never goes in the repo.
- A sender thread in the API batches: once a person's oldest unsent
  notification is `EMAIL_BATCH_SECONDS` old, they get one email listing
  everything pending. Failed sends retry up to 5 times. Caps per person per
  hour and per day keep the hub inside Gmail's limits.
- Each person picks which kinds they get by email, or turns email off, on
  **Settings**, and may send it to an address other than their login email.
  `POST /notifications/test` sends them a test email.
- Admins see the sender's state at `GET /notifications/status` (never the
  password).

## Agents

1. A person creates a token on **Settings** (browser login only, so a leaked
   token cannot mint more). Scopes: `tasks:read`, `tasks:write`,
   `tasks:create`, `comments:write`, `claims`, `git:write`, `docs:write`,
   `feedback:read`, `feedback:write`, `messages:read`, `messages:write` (the
   last two never a default; see "Messages") (bots: `tasks:propose`). Expiry is
   required, 90 days at most. Only a SHA-256 of the secret is stored.
2. The agent sends `Authorization: Bearer qhub_...` and, on every write,
   `X-Agent: <agent name>`. Everything it writes is marked `actor_kind=agent`
   with that name; nobody can set that flag by hand.
3. `POST /tasks/{id}/claim` takes a claim that follows activity: every event
   the holder records restarts a 48-hour clock. After 24 idle hours the holder
   gets a reminder (in the hub and by email); after 48 the hub frees the claim
   and sends the task back to its lane, telling the holder and the leads
   (`CLAIM_IDLE_WARN_HOURS`, `CLAIM_IDLE_FREE_HOURS`, `CLAIM_SWEEP_SECONDS`). One SQL statement decides the race, so a
   second agent gets `409`. Claims warn when a person goes over their WIP
   limit or another claimed task shares a file area.
4. `GET /tasks/{id}/brief` returns what an agent needs in about 2 KB.
   `GET /tasks/{id}/events?since=ID` returns only what changed.
5. Hand-back comments need `Summary:`, `Checks run:` and `Left:` lines; the
   summary becomes the task's rolling summary.
6. Text checks (`app/lint.py`) refuse private keys, tokens, `KEY=value`
   secrets, IP addresses and private paths, and strip invisible characters
   that can hide instructions. Arabic text and its direction marks pass.
7. Rate limits: login 5 per minute per address, token reads 300 and writes
   60 per minute.

The CLI and the agent skill that drive this API live in the Qader monorepo.

## Platform logs

The **Logs** page (`/server-logs`) and `GET /logs` show Qader production and
staging lines from Loki, newest first. The hub calls Grafana's Loki proxy
server-side with the `LOGS_*` settings; nobody else sees those credentials.
Until they are set the page says logs are not configured.

- **Who:** members, leads and admins on the web, and bots with `can_work`
  through their token (`tasks:read` is enough). Viewers and propose-only bots
  cannot. `logs_access` is on for every account; a lead turns it off on the
  People screen (`PUT /users/{id}/logs-access`).
- **Masking:** `app/logmask.py` masks emails, Saudi and international phone
  numbers, JWTs, bearer and API-key tokens, `password=...` style secrets and
  the last octet of IPv4 addresses in every line, for everyone but admins.
- **Limits:** `since` is 15m, 1h, 6h or 24h; `limit` 200 by default, 500 at
  most; `q` one line of 200 characters, sent to Loki as a quoted `|=` filter;
  `service` is a known group or a container Loki reported. 30 queries per person
  per minute, a 20 s timeout and an 8 MB cap on Loki's answer.
- **Audit:** every query that reaches Loki writes a `log_queries` row (who,
  agent, parameters, line count, outcome, duration); admins read them at
  `GET /logs/queries`.
- **Paging:** the answer's `next_before` goes back as `before` for older lines.

## Dual assignment

A task has `assignee_1_id` and `assignee_2_id`, both nullable. With two
assignees it stays **one shared task**: both see it in their queue and either
one can move it along. It is never split into subtasks. Every transition
records which programmer made it, so the audit trail stays precise even though
the task is shared.

## People

The leader's **People** screen creates accounts, edits names, emails and roles,
resets passwords, and deactivates or reactivates people. Leaders can promote
other leaders, so the role is handed over rather than being a fixed singleton.

**Accounts are deactivated, never deleted.** `tasks` and `task_events` both
carry non-nullable foreign keys into `users`, so a hard delete would either be
refused by the database or take the audit log — and with it every KPI — along
with the account. Deactivating sets `is_active = false`, which:

- blocks login, and **revokes any token the person already holds** — the guard
  is in `get_current_user`, so an open session stops working on its next
  request rather than lasting until the token expires;
- removes them from the assignment pickers, and rejects any attempt to assign
  them new work;
- leaves their existing tasks, event history and metrics untouched.

Deactivating someone who still holds open tasks is allowed, but the dialog
shows how many and warns that those tasks will sit in a queue nobody can act
on. Reassign them from the board first if the work needs to continue.

One rule is enforced server-side and cannot be clicked past: **a change may not
leave the system with no active leader.** Demoting or deactivating the last
active leader returns `409`, because there would be no way left to approve work
or restore anyone's access. Handing over works fine — promote someone first,
then demote yourself.

## Difficulty points

Every task carries a difficulty, set by the leader when it is created and
editable afterwards from the task detail view. The scale is Fibonacci —
**1, 2, 3, 5, 8, 13** — labelled Trivial through Huge. Off-scale values are
rejected by the API and by a `CHECK` constraint on the table; the allowed set
lives in one place, `POINT_VALUES` in `backend/app/models.py`.

The widening gaps are the reason for a Fibonacci scale rather than 1–5: they
remove the argument over whether something is a 6 or a 7, and they give a
genuinely large task a bucket of its own instead of squashing it into the top
of a linear range alongside work half its size.

**Difficulty is not priority.** Priority is urgency — when this needs to be
done. Points are effort — how much work it is. A one-line config fix can be
urgent and trivial at the same time, so the two are separate fields and the
picker says so.

## Data model

**users**: id, name, email, password_hash, role, is_active, created_at,
handle, github_login, sides, wip_limit

**tasks**: id, title, description, priority, points, status, due_date,
created_by, assignee_1_id, assignee_2_id, created_at, updated_at, side, tags,
areas, summary, version, restricted, pool (retired column), assign_only, resume_status, created_kind,
created_agent, claimed_by, claim_agent, claim_branch, claim_expires_at,
deploy_state, deploy_note, deployed_at, drop_reason

**task_events**: id, task_id, actor_id, event_type, from_status, to_status,
comment, timestamp, actor_kind, agent_name, token_id, data

**comments**, **task_criteria**, **git_links**, **api_tokens**: see
`backend/app/models.py`.

**feedback**, **feedback_votes**, **feedback_comments**, **feedback_settings**:
the feedback board (see "Feedback"). A notification points at a task or at a
feedback post (`notifications.task_id` or `notifications.feedback_id`), or at a
message (`notifications.message_thread_id` and `message_text_id`).

**message_threads**, **message_texts**, **message_people**: messages without a
task (see "Messages"). `message_people` holds the sender and everyone it was
sent to, with when each one read and answered it.

`task_events` is append-only: SQLite triggers refuse UPDATE and DELETE. It is
the sole input to every KPI. The KPI layer reads five event types:

| Event | When |
|---|---|
| `created` | A task is created |
| `status_changed` | Any ordinary move between stages |
| `rejected` | A leader sends work back out of review (comment required) |
| `approved` | A leader accepts work out of review |
| `closed` | The task's life cycle ends |

The other event types (claimed, released, assigned, field_changed, commented,
question_asked, question_answered, criterion_added, criterion_changed,
git_linked, deployed, dropped) feed the history view.

Approving writes `approved` **and** `closed` in one transaction. They are
separate KPI inputs: `approved` feeds the review pass rate, `closed` marks the
end of the cycle and anchors cycle time and the on-time check.

All timestamps are stored as naive UTC and converted to the viewer's local time
in the browser (`frontend/src/lib/format.js`).

## KPIs

Computed per programmer and for the team, over a selectable date range. All of
it is derived from `tasks` + `task_events`; there is no separate bookkeeping.

**Speed** — average and median cycle time (created → closed), plus average
dwell time in `to_do`, `in_progress_front`, `in_progress_back` and `in_review`,
a per-week cycle-time series for the trend chart, and **hours per point**.

**Quality** — rejection rate (`rejected` events ÷ review submissions) and
first-pass rate (tasks approved on a single submission ÷ tasks completed).

**Volume** — completions per week and per month and open work by status, each
reported twice: as a task count and as a points total, plus average points per
completed task.

**On-time** — share of completed tasks closed on or before their due date.
Tasks without a due date are excluded from the denominator rather than counted
as successes.

### Three decisions worth knowing about

**Volume is reported in points and in tasks, with points leading.** Counting
tasks alone rates a 13-point rewrite the same as a 1-point copy change, which
is what difficulty points exist to fix. But counting only points would hide
that someone shipped twelve things. Both figures are computed everywhere, the
dashboard leads with points, and the chart table views show both columns.

**Hours per point is total hours over total points**, not the average of each
task's own ratio. It is a rate, and the honest way to aggregate a rate is total
over total. Averaging per-task ratios lets a handful of 1-pointers — where a
few hours of ordinary latency dominates the number — swamp the figure: two
tasks at 100h/1pt and 20h/13pt average to 51 hours per point that way, against
a true 120/14 ≈ 8.6. Raw cycle time is kept alongside it, because that is what
a deadline is promised against.

**Credit follows assignment, not the actor.** A leader performs every `done`
transition, so crediting `task_events.actor_id` would hand the leader every
completion in the system. Metrics are instead attributed to a task's assignees.
A dual-assigned task counts in full for *both* of them, while the team total
counts it once — so the per-programmer figures deliberately sum to more than
the team figure.

**Open stages are excluded from dwell-time averages.** A task sitting in review
right now has an unfinished stay; averaging it in would drag every figure toward
zero. Currently-open work is reported separately as a count by status. Dwell
time also merges consecutive events that leave the status unchanged, so a
reassignment does not split one six-hour stay into two three-hour ones.

## API

Full, interactive reference: `/api/docs` on the server, `/docs` locally.

```
POST   /auth/login                  email + password -> JWT (rate limited)
GET    /auth/me                     current user
GET    /auth/users?role=            active-user directory
GET    /auth/scopes                 token scopes
GET    /auth/tokens                 your API tokens (browser login only)
POST   /auth/tokens                 create one; the secret is shown once
DELETE /auth/tokens/{id}            revoke (yours; a leader: anyone's)

GET    /users                       leader: everyone, with open-task counts
POST   /users                       leader: create an account
PATCH  /users/{id}                  leader: name, email, role, profile, is_active
POST   /users/{id}/password         leader: reset a password

POST   /tasks                       create (members: into backlog)
GET    /tasks                       ?mine ?ready ?lane ?side ?priority ?kinds ?subtasks ?claimable ?claimed ?idle_hours ?tag ?q ?status_filter ?include_closed
GET    /tasks/facets                counts for the same filters
GET    /tasks/inbox                 questions to you, your parked tasks, leader queues
GET    /tasks/{id}                  full detail: events, comments, criteria, links
GET    /tasks/{id}/brief            what an agent needs, about 2 KB
GET    /tasks/{id}/events?since=    events after an id
PATCH  /tasks/{id}                  edit fields (expected_version optional)
PATCH  /tasks/{id}/status           move a task; validated server-side (X-Dry-Run: 1 checks without writing)
POST   /tasks/status-batch          many moves, one result each, {items: [{task_id, status, comment?, expected_version?}]}
PATCH  /tasks/{id}/assign           leader: reassign
POST   /tasks/{id}/reject           leader: back to in_progress, comment required
POST   /tasks/{id}/approve          lead or review bot: close a task in review, {note}
POST   /tasks/{id}/send-back        lead or review bot: review comment, rejected, back to its lane and queue tag, {note, route_tag?}
POST   /tasks/{id}/reopen           lead: done back to in_review within 7 days, {reason?}
GET    /tasks/review-queue          tasks in review with hand-back, PRs, criteria, hours; ?side ?reviewable
POST   /tasks/{id}/claim            take or renew a lease (backlog or to_do moves to in_progress); 409 if someone holds it
POST   /tasks/{id}/criteria/{n}/take  take one part: a subtask for criterion n, claimed for you
POST   /tasks/{id}/release          drop your claim
GET    /tasks/{id}/comments
POST   /tasks/{id}/comments         note, question, answer, decision, review, handback
POST   /tasks/{id}/comments/{cid}/resolve
POST   /tasks/{id}/criteria         add an acceptance criterion
PATCH  /tasks/{id}/criteria/{n}     met (evidence required), dropped, open
POST   /tasks/{id}/git              link a branch, PR or commit (upserts)
PATCH  /tasks/{id}/deploy           none, staging, production + note
POST   /tasks/triage                lead: move many proposals at once
GET    /tasks/{id}/docs             documents on a task
POST   /tasks/{id}/docs             new document (Markdown)
GET    /tasks/{id}/docs/{slug}      read (?version=n); /raw for the text alone
PUT    /tasks/{id}/docs/{slug}      save a new version (base_version required)
GET    /tasks/{id}/docs/{slug}/history | /diff?from=&to= | POST /restore/{n}
POST   /tasks/{id}/files            upload (multipart field "upload")
GET    /tasks/{id}/files/{fid}      download; DELETE to remove
POST   /tasks/{id}/context          link a repo file or page; DELETE to remove
GET    /library                     documents and linked files, ?q ?repo ?kind
POST   /users/{id}/tokens           admin: issue a bot token (agent_name; review_sides for a review bot)
GET    /notifications               yours (?unread, ?order=asc|desc, ?expand); /count; POST /read {ids | all}
GET    /notifications/preferences   your email settings; PATCH to change (browser only)
POST   /notifications/test          send yourself a test email
GET    /notifications/status        admin: is email on, pending, failed, last error
GET    /tasks/templates             skeleton, required headings, criteria per kind
POST   /tasks/{id}/links            {kind: blocks|relates|duplicates, to_task_id}; DELETE /links/{lid}
POST   /tasks/{id}/split            one subtask per side: {parts: [{side, assignee_id?}], order?}
POST   /github/webhook              GitHub only (signed)

GET    /logs                        platform logs: ?env=prod|staging ?service ?level ?q ?since ?limit ?before
GET    /logs/services               services to filter by (groups, then containers)
GET    /logs/queries                admin: the latest log reads
PUT    /users/{id}/logs-access      lead: {enabled} switches one account's log reading
GET    /feedback                    posts: ?state=open|done|declined|all ?status ?type ?area ?for_me ?mine ?q ?sort=votes|new|answered
POST   /feedback                    post: {title, body, type, area, for}; answers `similar` open posts
GET    /feedback/similar?q=         open posts that look like this title
GET    /feedback/{id}               one post with replies and voters (12 or F-12)
PATCH  /feedback/{id}               author: text while new, close own; lead: status, reason, duplicate_of, task_id, area, for
POST   /feedback/{id}/vote          your "+1" (people only); DELETE takes it back
POST   /feedback/{id}/comments      reply: {body}
POST   /feedback/{id}/task          lead: make a task from the post and link the two
GET    /feedback/visibility         {visible}; PUT {visible} (admin, browser only)
GET    /messages                    your threads: ?show=all|unread|waiting|sent ?q (paged)
POST   /messages                    send: {to: [handle or id], everybody, subject, body, needs_answer, task_id}
GET    /messages/counts             {unread, waiting, attention}, in threads
GET    /messages/{id}               one thread with its texts (12 or M-12); the sender also gets `receipts`
POST   /messages/{id}/replies       reply: {body}
POST   /messages/{id}/read          you opened it: {up_to?} (the person, never their agent)
PATCH  /messages/{id}/texts/{tid}   author, 15 minutes: {body, subject?}
POST   /messages/{id}/close         sender: answered, done; /reopen opens it again
POST   /messages/{id}/texts/{tid}/hide  admin, browser only: hide one text, leave a trace
GET    /messages/hidden             admin, browser only: which texts were hidden, by whom, when
POST   /claude/fleet                the agent fleet push (signed like /claude/status)
GET    /claude/fleet                admin: run mode, seats, a day of push lines; ?history_hours=0..24
GET    /kpi/team   /kpi/me   /kpi/programmer/{id}
GET    /health
```

Error conventions: `401` unauthenticated, `403` wrong role or missing scope,
`404` missing *or not visible to you*, `409` an illegal transition, a claim
held by someone else, open criteria or a stale version, `422` invalid input or
text the hub refuses, `429` rate limited.

## Project layout

```
backend/
  app/
    main.py            app wiring, CORS, create_all
    config.py          settings from the environment
    database.py        engine, session factory, get_db
    models.py          User, Task, TaskEvent
    schemas.py         request/response models
    security.py        password hashing, JWT encode/decode
    deps.py            get_current_user + role guards
    transitions.py     the transition matrix — the workflow rules
    events.py          audit-log helper
    kpi/service.py     all KPI computation
    routers/           auth, tasks, kpi
  seed.py              demo accounts + backdated history
  tests/               pytest suite

frontend/
  src/
    api/client.js      fetch wrapper, token storage, error shaping
    auth/              AuthContext + route guard
    lib/               status constants, UTC → local formatting
    components/        board (kanban, cards, modals), kpi (charts, tiles), users
    pages/             Login, Board, KPI, Users
  scripts/
    check-routes.mjs   guards against client routes colliding with API paths
```

### Client routes vs API paths

The client routes are `/login`, `/board`, `/inbox`, `/documents`, `/guide`, `/metrics`, `/people`, `/server-logs`, `/shared-logins`, `/team-feedback`, `/team-messages` and `/settings`. None of them
may share a prefix with an API path (`/auth`, `/tasks`, `/users`, `/kpi`, `/logs`,
`/claude`, `/feedback`, `/messages`, `/health`), because the Vite dev proxy matches by prefix: a client route named
after an API prefix gets handed to the backend on any hard page load — a
refresh, a pasted link, a bookmark — while clicking through the app still works.
That is why the metrics page is `/metrics` and not `/kpi`, and the people page
is `/people` and not `/users`.

`npm run check:routes` enforces this, and `npm run build` runs it first.

## Claude logins

The team shares a few Claude subscription accounts. The **Claude logins** page
(`/shared-logins`) shows one card per account: its name and the email address
you sign in to Claude with, the weekly usage as the main bar, the 5-hour
session and the Fable week as two smaller bars under it, who is using it and
who held it last.

- The page starts **hidden from the team**. The flag is in the database
  (`claude_relay_state.team_visible`, false after the migration), so showing
  it needs no deploy. While hidden, people who are not admins get 404 from the
  people endpoints (`/claude/accounts`, hold, release, signed-in, reveal) and
  see no nav link; admins use everything; the machine endpoints and the
  watcher keep running. An admin presses **Show to the team** on the page
  (or **Hide from the team** later): `PUT /claude/visibility {"visible": bool}`,
  browser login only, recorded in `claude_audit` as `show` / `hide`.
  `GET /claude/visibility` tells any signed-in person `{"visible": bool}`;
  the web app shows the link by it.
- Under each usage bar the card says when that limit resets, in your local
  time and as a distance: "Resets Sat 29 Nov, 15:00 (in 20 h)", for the
  week, the 5-hour session and the Fable week (Fable's own weekly limit). After the reset time passes it says
  "Reset; new usage not checked yet" until the next usage push; with no reset
  time it says nothing. A line under the page title names the next weekly
  reset among the accounts you see.
- **Use this account** holds it for `CLAUDE_HOLD_MINUTES` (5). Nobody else
  can hold it meanwhile; taking another account lets go of the first.
- The person then asks Claude for a login email. The account owner's Gmail
  forwards Anthropic mail to a relay mailbox, and a Google Apps Script there
  posts each email to `POST /claude/ingest`. The code or link shows only to
  the person holding the account when it arrived (behind a **Show** button
  that is logged). With no hold, only admins see it.
- **I'm signed in** ends the hold and records the sign-in; it also works just
  after the hold ended, until someone else takes the account.
- An email that lands up to `CLAUDE_LATE_MINUTES` after its holder pressed
  **I'm signed in** still belongs to that hold, and an email dated up to a
  minute before a hold started goes to it (people often ask Claude first).
- The relay runs a minute or two behind. An email that lands after the hold
  ended still goes to it within `CLAUDE_LATE_MINUTES` (3), unless the person
  let go or someone else took the account; an email dated before a hold began
  never goes to that hold. A running hold gets at least 2 more minutes when an
  email arrives. **More time** stops at `CLAUDE_HOLD_MAX_MINUTES` (15).
- The page marks a **suggested** account (free, most room: weekly first, then
  session; stale or unknown usage counts as fuller) and warns at 80%. The
  weekly figure is the fuller of the all-models week and the Fable week; an
  account at 90% or more on either is never suggested. An unknown Fable week
  changes nothing. A limit
  whose reset time passed counts as 0; usage older than
  `CLAUDE_USAGE_STALE_HOURS` (6) shows greyed.
- Browser notifications (asked on the first hold): the login email arrived,
  the hold ends in a minute, and an account you chose **Tell me when free** on
  is free. The page keeps checking in a hidden tab while you wait.
- The relay checks in at `POST /claude/heartbeat` every 5 minutes. A watcher
  thread (`CLAUDE_WATCH`, every minute) alerts admins when it is silent for
  `CLAUDE_RELAY_SILENT_MINUTES` (15) and when an account's last
  `CLAUDE_NO_EMAIL_HOLDS` (3) holds, by at least two people, ran out with no
  email and nothing was relayed for it meanwhile (one person retrying is
  usually a browser already signed in, which gets no email); ingest alerts on a login email with no hold and on an email the
  relay could not read (`parser_miss`). Alerts show on the page for admins and
  go to Telegram when `CLAUDE_ALERT_TELEGRAM_TOKEN` and `_CHAT` are set. Every
  member sees a banner while the relay is silent.
- **Recent holds** says what happened on each: signed in, opened the code
  without confirming, code not opened, or no email came.
- **Using this account** lists the people who pressed **I'm signed in** on the
  account, one line per person (a newer sign-in replaces their older one),
  with when they signed in and an estimated login end: sign-in plus
  `CLAUDE_MEMBER_LOGIN_DAYS` (28), shown as "login ends about 2 Jan". Nobody
  can take themselves off the list, so the team always knows who used each
  account; a line goes when its estimated end passes. Admins' sign-ins are
  hidden from the team; admins see every line, their own too.
- **Signed in on (servers)**, the machines the status job reports (CS, GPU-1,
  GPU-2), goes to admins only: `logins` is left out of the reply for everyone
  else.
- Each account's sign-in email (`claude_accounts.email`) shows to everyone who
  sees the account. Admins set it with `PUT /claude/accounts/{name}`
  (`"email"`; left out keeps it, empty clears it). It lives only in the
  server's database, never in this repo.
- Accounts are `team` (people with the member or lead role) or `admin`
  (admins only); admins add them with `PUT /claude/accounts/{name}`
  (`label`, `email`, `visibility`, `sort`, `is_active`).
- An admin's hold shows to others as "busy" with no name and stays out of the
  history.
- `POST /claude/status` takes usage and login ends from a job on a machine
  that holds the logins: per account `session_pct` / `session_resets_at`,
  `weekly_pct` / `weekly_resets_at`, `fable_pct` / `fable_resets_at` and
  `logins`. A field left out keeps its stored value.
- `POST /claude/ingest` answers `notify_admin`. It is true when the email
  came with no hold, when an admin holds the account, and for non-login mail
  (`gmail_forwarding`, `parser_miss`, `notice`); false when a team member's
  hold gets it. The relay sends the email to the admin's Telegram only on
  true, so a member's login code reaches that member alone.
- **Agent fleet (admins only).** A job on the coding server posts the run mode
  and every registered agent seat to `POST /claude/fleet` every 5 minutes:
  `{sent_at, mode: {mode, why, since, forced_until, forced_by}, seats: [{name,
  server, role, state, account, mode, task, progress_at, owner, reach,
  hub_agent, aliases}], unregistered}`. The hub keeps the pushes of the last
  `CLAUDE_FLEET_KEEP_HOURS` (24); the newest is the live view. The page shows
  a section to admins with the mode, an UNREGISTERED badge when agents run
  without a registry entry, the time of the last push (stale after
  `CLAUDE_FLEET_STALE_MINUTES`, 20) and the seats grouped by server and role;
  how to reach a seat unfolds on hover or focus. `GET /claude/fleet` answers
  the same to admins (`qhub fleet`). A task whose live claim belongs to an
  agent with a seat (`hub_agent` or one of its `aliases`) shows admins that
  seat's role and mode (`seat` on the task); the label comes from the newest
  push and nothing is stored per task. Others get `seat: null`.
- The machine endpoints check `X-Relay-Signature: sha256=<HMAC-SHA256 of the
  raw body>` with `CLAUDE_RELAY_SECRET`, refuse a `sent_at` older than 10
  minutes, and answer 404 until the secret is set. Relayed emails are deleted
  after `CLAUDE_ITEM_HOURS` (24). The relay sends short names (`a1`, `a2`,
  ...), not addresses.

## Feedback

The **Feedback** page (`/team-feedback`) is where the team and its agents post
a suggestion, a bug, a request or a question about the platform, the hub or
the way we work. Everyone reads every post and its answer, so the same thing
is asked once. It sits next to the board because most posts never become
work: a post has votes and a thread, and no claim, criteria or points.

- The page starts **hidden from the team**. The flag is in the database
  (`feedback_settings.team_visible`, false after the migration). While hidden,
  only admins see the link and use the API; everyone else gets 404. An admin
  presses **Show to the team** on the page (or **Hide from the team** later):
  `PUT /feedback/visibility {"visible": bool}`, browser login only.
  `GET /feedback/visibility` tells any signed-in person `{"visible": bool}`.
  Nobody outside the admins gets a notification about the board while it is
  hidden.
- **A post**: title, text (Markdown), type (`suggestion`, `bug`, `request`,
  `question`), optional area, optional "for" person, status. Left empty, "for"
  means the admins. IDs read `F-12`, apart from `HUB-12` tasks.
- **Statuses**: `new`, `seen`, `planned`, `done`, `declined`, `duplicate`.
  `planned` means a task exists. Declining needs a reason. A post turns `seen`
  when a lead or its "for" person replies.
- **Who does what**: everyone with an account reads; members, leads and admins
  post, reply and vote; a viewer only reads. Leads and admins set the status,
  the area and the "for" person. The author edits the text while the post is
  new and may close their own post as done or withdraw it.
- **Votes**: one "+1" per person. Agents and bots do not vote.
- **Similar posts**: `GET /feedback/similar?q=` scores open posts against a
  title with the same scoring as tasks; the form shows them while you type and
  `POST /feedback` answers them in `similar`. Nothing is refused.
- **Duplicates**: a lead sets `duplicate` with `duplicate_of`; the votes move
  to the post that is kept, once per person. A chain lands on the last post.
- **Make a task** (leads): `POST /feedback/{id}/task` builds the task through
  the same code as `POST /tasks`, so the kind's required headings, the text
  checks, the duplicate check and the event log all apply. The kind comes from
  the type (bug: bug; suggestion and request: feature; question: chore) and
  can be changed. The post becomes `planned`, the task shows **From feedback
  F-n** (`tasks.from_feedback_id`), and each links to the other. A lead can
  link an existing task instead with `PATCH /feedback/{id} {"task_id": n}`.
- **Agents**: a token with `feedback:read` reads the board (it does not need
  `tasks:read` for that) and one with `feedback:write` posts and replies; the
  post shows the agent's name. New personal tokens hold both. A bot holds them
  only when an admin ticks them on its token.
- **Notifications**: a new post goes to its "for" person (or the admins) and
  the leads; a reply or a status change goes to the author and the voters;
  `@handle` notifies as on tasks. Nobody hears about their own action and a
  bot hears only when tagged. These rows carry `feedback_id` and no task
  (`notifications.task_id` is nullable since migration 0016) and join the same
  email batches. Kinds: `feedback_new`, `feedback_reply`, `feedback_status`.

## Messages

The **Messages** page (`/team-messages`) is for telling people something that is
not a task: one person, several, or everybody. People reply underneath, in the
same thread. It is not a chat: no typing signs, groups, files or reactions.

- **Who sees a thread**: the sender and the people it was sent to. Everyone
  else gets 404, admins included.
- **Who writes**: members, leads and admins send. A viewer can be sent a
  message, reads it and replies, but starts none. "Everybody" is every person
  with an active account at that moment, viewers included; somebody who joins
  later does not get it. A bot gets a message only when it is named, and never
  from another bot.
- **Needs an answer, or just for information**: the sender chooses. A message
  that needs an answer stays marked for each person until they reply or the
  sender closes it, also after they read it.
- **Read by**: only the sender sees who read it and when. Opening the thread in
  the browser counts as reading; "Mark all read" in the bell does not. An
  agent cannot mark its person's messages as read.
- **Bell**: one unread line for each thread and person, however many replies
  arrive. In a message to everybody, the replies of the others are news for the
  sender only; the rest can read them in the thread. Kinds: `message_ask`,
  `message_new`, `message_reply`.
- **Email**: one for each person when a message needs an answer, and one to the
  sender for the first reply to it. A message for information sends none. The
  two kinds are on until a person switches them off in Settings, also for
  somebody who saved a list before messages existed
  (`users.message_email_chosen`). An email that is still waiting is dropped when
  the message was answered, closed or hidden in the meantime.
- **Edit, close, hide**: the author edits a text for 15 minutes and it shows
  "edited". The sender closes the thread, and can open it again. An admin hides
  a text: its words disappear for everybody and a line says who hid it and
  when. This works by number for a thread the admin is not in, and
  `GET /messages/hidden` lists the traces, never the words. Hiding the first
  text hides the subject too and closes the thread.
- **Linked task**: the title shows only to people who may see the task; the
  others see its number. Decisions about a task stay on the task.
- **Agents**: reading needs `messages:read`, writing needs `messages:write` as
  well, because every write answers the thread. No token gets either by default:
  a person ticks them on their token, an admin on a bot's.
  `GET /auth/scopes` leaves them out unless you add `?optional=true`, so an old
  open page cannot tick them. A token without `messages:read` sees in
  `/notifications` only the number ("M-12") and whether it waits for an answer.
  A personal token also sends `asked_by_person: true` with each text, close and
  reopen, or gets 422: an agent writes only when its person asked. The hub cannot check that; it makes the agent say it. The
  agent's name shows beside the person's. All agents of one account together
  start 10 messages, 2 of them to everybody, and write 40 replies in 24 hours.
  For an agent, text by others carries `untrusted: true`, also in
  `/notifications`.
- **Look at it locally**: `powershell -ExecutionPolicy Bypass -File scripts/demo-messages.ps1`
  starts the hub with made-up people and messages, and cleans up when it stops.

## Configuration

Backend settings come from the environment (or a `backend/.env` file):

| Variable | Default | Notes |
|---|---|---|
| `APP_ENV` | `development` | `production` refuses a known or short `SECRET_KEY`; docker-compose sets it |
| `SECRET_KEY` | `dev-secret-change-me` | **Change this outside local development** |
| `DATABASE_URL` | `sqlite:///./taskflow.db` | |
| `ACCESS_TOKEN_EXPIRE_MINUTES` | `480` | |
| `CORS_ORIGINS` | Vite's dev origins | |
| `API_TOKEN_MAX_DAYS` | `90` | Longest API token lifetime |
| `RATE_LOGIN_PER_MINUTE` | `5` | Per address and email |
| `RATE_TOKEN_READS_PER_MINUTE` / `RATE_TOKEN_WRITES_PER_MINUTE` | `300` / `60` | Per token |
| `AGENT_MESSAGES_PER_DAY` / `AGENT_MESSAGE_REPLIES_PER_DAY` | `10` / `40` | Messages the agents of one account may start, and replies they may write, in 24 hours |
| `AGENT_EVERYBODY_PER_DAY` | `2` | How many of those new messages may go to everybody |
| `MESSAGE_EDIT_MINUTES` | `15` | How long an author may edit a message |
| `LINT_BLOCKED_ID_PREFIXES` | empty | Task ID prefixes the text check refuses |
| `REVIEW_TAGS` | `cs-queue-*,cs-fallback` | Tag patterns a review bot may add or remove |
| `LOGS_GRAFANA_URL` / `LOGS_LOKI_UID` / `LOGS_GRAFANA_TOKEN` | empty | Grafana base URL, Loki datasource UID, Viewer service-account token; logs stay off until all three are set |
| `LOGS_CF_CLIENT_ID` / `LOGS_CF_CLIENT_SECRET` | empty | Cloudflare Access service token, when Grafana sits behind Access |
| `LOGS_RATE_PER_MINUTE` / `LOGS_TIMEOUT_SECONDS` / `LOGS_MAX_BYTES` | `30` / `20` / `8000000` | Log queries per person per minute, Loki timeout, largest answer read |
| `CLAUDE_RELAY_SECRET` | empty | Signs `/claude/ingest`, `/claude/status` and `POST /claude/fleet`; they answer 404 while empty |
| `CLAUDE_FLEET_KEEP_HOURS` / `CLAUDE_FLEET_STALE_MINUTES` | `24` / `20` | How long fleet pushes are kept; when the newest shows as stale |
| `STATUS_BATCH_MAX` | `100` | Most moves in one `POST /tasks/status-batch` |
| `CLAUDE_ALERT_TELEGRAM_TOKEN` / `CLAUDE_ALERT_TELEGRAM_CHAT` | empty | Where relay alerts go; page only while empty |
| `CLAUDE_HOLD_MINUTES` / `CLAUDE_CODE_MINUTES` / `CLAUDE_ITEM_HOURS` | `5` / `10` / `24` | Hold length, when a code shows as expired, when relayed emails are deleted |

## Deployment

A push to `main` deploys to `https://tasks.qader.vip`. GitHub Actions
(`.github/workflows/deploy.yml`) runs one job on a self-hosted runner on the
Qader staging server (label `taskflow`), so it uses no GitHub-hosted minutes.
`scripts/deploy.sh` then:

1. takes the shared deploy lock (`/tmp/qader-deploy.lock`), so it never
   builds while the Qader staging deploy builds;
2. waits for the lock and then for 2 GB of free memory (30 minutes at most each);
3. runs the test suite in a Docker build stage; a failure stops here;
4. backs up the database from the running container to `/data/backups`
   (newest 14 kept);
5. rebuilds and restarts; the API container runs `python migrate.py` first;
6. waits for `/api/health`, or prints the logs and the restore steps.

Never add a `pull_request` trigger to the workflow: the runner sits on the
staging server.

### How the pieces connect

- `docker-compose.yml` runs two containers under the project name `taskflow`:
  `taskflow_api` (uvicorn, one worker) and `taskflow_web` (nginx serving the
  Vite build).
- Both join the external Docker network `qader_qader_network`. The Qader nginx
  container owns ports 80 and 443, terminates TLS, and forwards every request
  for `tasks.qader.vip` to `taskflow_web:80`. Neither TaskFlow container
  publishes a host port.
- The frontend is built with `VITE_API_URL=/api`. `taskflow_web` strips `/api`
  and forwards the rest to FastAPI, so the backend routes keep their plain
  paths. The API docs live at `/api/docs`.
- Keep uvicorn at one worker. Several workers writing to one SQLite file cause
  `database is locked` errors.
- Keep the project name, both container names and the network name as they
  are. The Qader nginx config addresses `taskflow_web` by name.

### Server state

- Secrets live in `/opt/docker/taskflow/.env` on the server, never in the repo.
  Copy `.env.example` there, set a real `SECRET_KEY`, and `chmod 600` it.
- The database lives in the Docker volume `taskflow_taskflow_data`, at
  `/data/taskflow.db` inside `taskflow_api`. Deploys keep it.
- Seed the first leader account once, after the first deploy:
  ```sh
  docker exec -it taskflow_api python seed.py --email <you> --name "<name>"
  ```
  It prints a random password once. `seed.py --reset` is refused when
  `APP_ENV=production`.
- Back up by hand: `docker exec taskflow_api python backup.py /data/backups --label manual`.

### Schema changes

Alembic manages the schema (`backend/migrations/`). Add a revision under
`migrations/versions/` for every model change; the API container applies it
on start, after `deploy.sh` has taken a backup. `migrate.py` stamps a
database made by the old `create_all` start-up at the baseline before
upgrading it, so the staging database moves over without manual SQL.

### Going back

Going back over a migration needs two things together: the database file from
before the deploy, and the code from before it. The old code alone does not
work: `migrate.py` stops at a revision it does not know ("Can't locate revision
identified by '0020'"), so the API container never starts. The backup alone does
not work either: the new code migrates it again on start.

Everything written in the hub after the backup is lost, tasks and comments too.
So first take a copy of the file as it is now.

1. Tell the team to stop writing, then copy the file as it is now:
   `docker exec taskflow_api python backup.py /data/backups --label before-going-back --keep 0`
2. In the folder the deploy ran in, stop the API: `docker compose stop api`
3. Find the backup from before the deploy; its name ends in
   `-pre-deploy-<new commit>.db`:
   `docker run --rm -v taskflow_taskflow_data:/data alpine ls -1 /data/backups`
4. Put it in place, and remove SQLite's side files, which belong to the newer
   database:
   `docker run --rm -v taskflow_taskflow_data:/data alpine sh -c 'cp /data/backups/<file> /data/taskflow.db && rm -f /data/taskflow.db-wal /data/taskflow.db-shm'`
5. Start the old code: `git checkout <commit before the deploy>`, then
   `docker compose up -d --build`
6. Check: `docker exec taskflow_web wget -qO- http://127.0.0.1/api/health`, and
   `docker exec taskflow_api python migrate.py --check` shows the old revision
   as current and newest.
7. Revert the merge on `main` before anybody pushes to it. A push to `main`
   deploys, and would bring the new code back.

### Running the containers locally

The compose file reads its env file from `TASKFLOW_ENV_FILE`, falling back to
the server path. To try the production build on your machine:

```sh
docker network create qader_qader_network
printf 'SECRET_KEY=%s\nDATABASE_URL=sqlite:////data/taskflow.db\n' "$(python3 -c 'import secrets;print(secrets.token_urlsafe(48))')" > /tmp/taskflow.env
TASKFLOW_ENV_FILE=/tmp/taskflow.env docker compose up -d --build
docker exec taskflow_web wget -qO- http://127.0.0.1/api/health   # {"status":"ok"}
docker exec taskflow_api python seed.py --email lead@example.com --password test-password-1234
```

To click through the UI, add `ports: ["8080:80"]` to `web` for the test only
and open `http://localhost:8080`. Remove the port before you commit. Clean up
with `docker compose down -v && docker network rm qader_qader_network`.

## Notes for future work

- Browser logins keep their token in `localStorage`, which is fine for an
  internal tool but is not XSS-proof. Move to an httpOnly cookie if this is
  ever exposed more widely.
- KPI aggregation folds tasks in Python rather than in SQL. That is the right
  trade at this team's scale. Revisit if the task table reaches the tens of
  thousands.
- Next steps: GitHub webhook for PR and deploy state, task documents with
  version history, task links and subtasks, templates per task kind, a triage
  queue for machine-filed proposals.
