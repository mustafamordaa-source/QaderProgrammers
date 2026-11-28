// Why a task cannot move, and what to do about it. One place for the words, so
// the board drag, the task view and the guide say the same thing.
//
// Mirrors check_transition (backend/app/transitions.py) and the checks in
// change_status, _assign_block and split_task (backend/app/routers/tasks.py),
// in the server's order. The server stays the judge: when it refuses a request,
// show its own message (see refusalFix for the matching next step).
import {
  LEADER_ONLY_MOVES,
  STATUS_LABELS,
  claimableNow,
  hasLeadRights,
  isClosed,
  isParked,
  isReadOnlyUser,
  isWorkerOn,
  moveNeedsCriteriaMet,
  reachableTargets,
  taskIdList,
} from './constants.js'

const label = (status) => STATUS_LABELS[status] ?? status

/** "1 open acceptance criterion" / "3 open acceptance criteria". */
export function criteriaCount(n) {
  return `${n} open acceptance criteri${n === 1 ? 'on' : 'a'}`
}

/** The number of the first open criterion, when the task carries its criteria. */
export function firstOpenCriterion(task) {
  return (task?.criteria ?? []).find((c) => c.state === 'open')?.n ?? null
}

/** Ids of the subtasks still open, when the task carries its children. */
export function openSubtaskIds(task) {
  return (task?.children ?? []).filter((child) => !isClosed(child.status)).map((child) => child.id)
}

/**
 * Moves that open a comment box first: 'required' for drop and send-back,
 * 'optional' when parking a task, null otherwise.
 */
export function commentRule(from, to) {
  if (to === 'dropped') return 'required'
  if (from === 'in_review' && to === 'in_progress') return 'required'
  if (to === 'blocked' || to === 'needs_confirm') return 'optional'
  return null
}

/**
 * Where the claim that started this task took it from ('backlog' or 'to_do'),
 * read from the task's events when it carries them. Mirrors _claim_origin.
 */
export function claimOrigin(task) {
  const events = [...(task?.events ?? [])].sort((a, b) => (b.id ?? 0) - (a.id ?? 0))
  for (const event of events) {
    if (event.event_type === 'status_changed' && event.to_status === 'in_progress') {
      const claimed = String(event.comment ?? '').startsWith('Claimed')
      return claimed && ['backlog', 'to_do'].includes(event.from_status) ? event.from_status : null
    }
  }
  return null
}

/** The words on a move button. */
export function moveLabel(task, target, isLead) {
  if (isLead && task.status === 'in_review') {
    if (target === 'done') return 'Approve & close'
    if (target === 'in_progress') return 'Send back to In progress'
  }
  if (target === 'dropped') return 'Drop…'
  // The server sends work claimed from the backlog back there, not to To do.
  if (!isLead && task.status === 'in_progress' && target === 'to_do' && claimOrigin(task) === 'backlog') {
    return 'Back to Backlog'
  }
  if (isParked(task.status) && target === (task.resume_status || 'to_do')) {
    return `Resume: ${label(target)}`
  }
  return label(target)
}

function notWorkerBlock(task, user) {
  if (claimableNow(task, user)) {
    return {
      code: 'not_worker',
      reason: 'Only the people on this task can move it. Claim it first.',
      fix: { kind: 'claim', label: 'Claim it' },
    }
  }
  const why = task.claim_block_text ? ` You cannot claim it now: ${task.claim_block_text}.` : ''
  return {
    code: 'not_worker',
    reason: `Only the people on this task can move it.${why} Ask a lead to assign you.`,
    fix: null,
  }
}

/**
 * Why `user` cannot move `task` to `target` now: { code, reason, fix } or null
 * when the move is open. `fix` is the next step the screen can offer:
 * { kind: 'criteria' | 'tasks' | 'claim' | 'handback', label, n?, ids? }.
 *
 * `actor: 'agent'` adds the hand-back rule the server applies to agents;
 * `hasHandback` says a hand-back was posted since the last claim.
 */
export function moveBlock(task, user, target, { actor = 'human', hasHandback = false } = {}) {
  if (!task) return null
  const from = task.status
  const to = label(target)

  if (from === target) return { code: 'same', reason: `It is already in ${to}.`, fix: null }
  if (from === 'done') return { code: 'closed', reason: 'Done tasks stay in Done.', fix: null }
  if (from === 'dropped') {
    return { code: 'closed', reason: 'Dropped tasks stay closed. File a new task to pick the work up again.', fix: null }
  }
  if (!reachableTargets(from, task.resume_status).includes(target)) {
    if (isParked(from)) {
      const back = label(task.resume_status || 'to_do')
      return {
        code: 'not_reachable',
        reason: `It is waiting. Resume it to ${back} first, then move it to ${to}.`,
        fix: null,
      }
    }
    return { code: 'not_reachable', reason: `${label(from)} tasks cannot go straight to ${to}.`, fix: null }
  }

  if (!hasLeadRights(user)) {
    if (isReadOnlyUser(user)) return { code: 'viewer', reason: 'Viewer accounts are read-only.', fix: null }
    if (target === 'done') {
      const reason =
        from === 'in_review'
          ? 'Only a lead can move it to Done. It waits for a lead to approve it or send it back.'
          : 'Only a lead can move it to Done. Ask a lead.'
      return { code: 'lead_only', reason, fix: null }
    }
    if (target === 'dropped') {
      return { code: 'lead_only', reason: 'Only a lead can drop a task. Ask a lead, and say why.', fix: null }
    }
    if (LEADER_ONLY_MOVES.has(`${from}>${target}`)) {
      return {
        code: 'lead_plans',
        reason: `Only a lead can move it from ${label(from)} to ${to}. Leads decide what enters the plan.`,
        fix: null,
      }
    }
    if (from === 'in_review' && target === 'in_progress') {
      return { code: 'lead_review', reason: 'Only a lead can send it back out of review.', fix: null }
    }
    if (!isWorkerOn(task, user)) return notWorkerBlock(task, user)
  }

  const blockers = task.blocked_by ?? []
  if (target === 'in_progress' && from !== 'in_review' && blockers.length > 0) {
    return {
      code: 'blocked_by',
      reason: `Blocked by open task ${taskIdList(blockers)}. Finish or unlink it first.`,
      fix: { kind: 'tasks', label: 'Open', ids: blockers },
    }
  }
  if (target === 'done') {
    const ids = openSubtaskIds(task)
    const count = task.children_open ?? ids.length
    if (ids.length > 0) {
      return {
        code: 'subtasks_open',
        reason: `Subtasks still open: ${taskIdList(ids)}. Close them first.`,
        fix: { kind: 'tasks', label: 'Open', ids },
      }
    }
    if (count > 0) {
      return {
        code: 'subtasks_open',
        reason: `${count} subtask${count === 1 ? ' is' : 's are'} still open. Close ${count === 1 ? 'it' : 'them'} first.`,
        fix: null,
      }
    }
  }
  if (moveNeedsCriteriaMet(target) && (task.criteria_open ?? 0) > 0) {
    return {
      code: 'criteria_open',
      reason: `Close its ${criteriaCount(task.criteria_open)} first: mark each met with evidence, or drop it with a reason.`,
      fix: { kind: 'criteria', label: 'Open criteria', n: firstOpenCriterion(task) },
    }
  }
  if (target === 'in_review' && actor === 'agent' && !hasHandback) {
    return {
      code: 'handback',
      reason: 'Post a hand-back comment before review: Summary, Checks run and Left.',
      fix: { kind: 'handback', label: 'Write the hand-back' },
    }
  }
  return null
}

/**
 * Every status the workflow reaches from here, each with the reason it is
 * closed to this person (`block`) and its comment rule. Empty for a closed task.
 */
export function moveOptions(task, user, opts) {
  if (!task || isClosed(task.status)) return []
  return reachableTargets(task.status, task.resume_status).map((status) => ({
    status,
    label: label(status),
    block: moveBlock(task, user, status, opts),
    comment: commentRule(task.status, status),
  }))
}

/** Blocked options that share one reason, in order: [{ reason, fix, code, statuses }]. */
export function groupBlocks(options) {
  const groups = []
  for (const option of options) {
    if (!option.block) continue
    const group = groups.find((g) => g.reason === option.block.reason)
    if (group) group.statuses.push(option.status)
    else groups.push({ ...option.block, statuses: [option.status] })
  }
  return groups
}

/** One line for a task that has no moves at all (closed), or null. */
export function closedLine(task) {
  if (task?.status === 'done') return 'Done tasks stay in Done.'
  if (task?.status === 'dropped') return 'Dropped tasks stay closed. File a new task to pick the work up again.'
  return null
}

/** What "Waiting" means for a parked task and where it returns to, or null. */
export function waitingLine(task) {
  if (!task || !isParked(task.status)) return null
  const back = label(task.resume_status || 'to_do')
  if (task.status === 'blocked') {
    return `Waiting: blocked. It returns to ${back} when someone resumes it.`
  }
  return `Waiting for confirmation. It returns to ${back} once every open question has an answer, or when someone resumes it.`
}

/** The move a drop on a board column would ask for (comment and all), or null. */
function columnBlocks(column, task, user) {
  return column.statuses.map((status) => ({ status, block: moveBlock(task, user, status) }))
}

/**
 * One short line on why `task` cannot be dropped on `column`, or null when the
 * drop works. `canDrop` is the board's own answer (dropTarget found a status).
 */
export function columnBlockReason(column, task, user, canDrop) {
  if (!task || column.statuses.includes(task.status) || canDrop) return null
  const checked = columnBlocks(column, task, user)
  const open = checked.find((item) => !item.block)
  if (open && commentRule(task.status, open.status) === 'required') {
    return `Moving it to ${column.label} needs a comment. Open the task and do it there.`
  }
  const real = checked.find((item) => item.block && item.block.code !== 'not_reachable')
  return (real ?? checked[0])?.block?.reason ?? null
}

/**
 * The next step that goes with a refusal the server sent, read from its
 * message: { kind, label, ids? } or null. The message itself is shown as is.
 * A stale version needs no step: the task view reloads by itself.
 */
export function refusalFix(message, task = null) {
  const text = String(message ?? '')
  const ids = [...text.matchAll(/#(\d+)/g)].map((m) => Number(m[1]))
  if (/acceptance criteria still open|evidence is required|say why in 'evidence'/i.test(text)) {
    return { kind: 'criteria', label: 'Open criteria', n: firstOpenCriterion(task) }
  }
  if (/subtasks still open|blocked by open task/i.test(text) && ids.length > 0) {
    return { kind: 'tasks', label: 'Open', ids }
  }
  if (/hand-back/i.test(text)) return { kind: 'handback', label: 'Write the hand-back' }
  return null
}

/** Why `user` cannot hand this task to someone (mirrors _assign_block), or null. */
export function assignBlockReason(task, user) {
  if (!task || task.can_assign || hasLeadRights(user)) return null
  if (isReadOnlyUser(user)) return 'Viewer accounts cannot assign tasks.'
  if (task.restricted) return 'Restricted work: only a lead assigns it.'
  if (task.assign_only) return 'A lead assigns this one to a chosen person. Ask a lead.'
  if (isClosed(task.status) || task.status === 'proposed') {
    return `A ${label(task.status).toLowerCase()} task cannot be assigned.`
  }
  if (task.assignee_1_id || task.assignee_2_id) {
    return 'Someone else is assigned. Ask them or a lead to hand it over.'
  }
  return 'You cannot assign this task. Ask a lead.'
}

/** Why `user` cannot edit the task, its criteria or its links, or null. */
export function editBlockReason(task, user) {
  if (!task) return null
  if (isReadOnlyUser(user)) return 'Viewer accounts are read-only.'
  if (isWorkerOn(task, user)) return null
  return claimableNow(task, user)
    ? 'Only the people on this task can change it. Claim it first.'
    : 'Only the people on this task can change it. Ask a lead to assign you.'
}

/** Why `user` cannot add a subtask here, or null. */
export function subtaskBlockReason(task, user) {
  if (!task) return null
  if (isReadOnlyUser(user)) return 'Viewer accounts are read-only.'
  if (isClosed(task.status)) return 'The task is closed. Subtasks go on open tasks.'
  if (task.parent_id) return 'This is a subtask. Add the new one to its parent.'
  return null
}

/** Why `user` cannot split this task by side, or null. */
export function splitBlockReason(task, user) {
  const base = subtaskBlockReason(task, user)
  if (base) return base
  if (task.status === 'proposed') return 'A lead has to accept this proposal before it is split.'
  if (!isWorkerOn(task, user)) {
    return claimableNow(task, user)
      ? 'Only the people on this task can split it. Claim it first.'
      : 'Only the people on this task can split it. Ask a lead to assign you.'
  }
  return null
}

// The guide's "Why can't I move this task?" table: what you see, why, what to do.
export const MOVE_RULES = [
  [
    'In review or Done is locked',
    'An acceptance criterion is still open. Subtasks copy the criteria of the part they were taken from.',
    'Open the Criteria tab. Mark each one met and paste the evidence (a PR link, or the command and its result), or drop it and say why.',
  ],
  [
    'Done is locked on a parent task',
    'A subtask is still open.',
    'Open each subtask from the Links tab and finish or drop it.',
  ],
  [
    'In progress is locked',
    'An open task blocks this one.',
    'Finish the blocking task, or remove the link in the Links tab.',
  ],
  [
    'Done and Drop are locked',
    'Only a lead closes or drops a task.',
    'Move it to In review. A lead approves it or sends it back.',
  ],
  [
    'Backlog and To do are locked',
    'Leads decide what enters the plan.',
    'Ask a lead to plan it, or claim it from To do.',
  ],
  [
    'Every move is locked',
    'You are not an assignee and you do not hold the claim.',
    'Claim the task, or ask a lead to assign you. The Claim box says why when you cannot claim.',
  ],
  [
    'Drop or Send back asks for text',
    'The reason goes into the task history.',
    'Write one or two lines and confirm.',
  ],
  [
    'An agent cannot send its work to review',
    'Agents post a hand-back comment first.',
    'Post a comment of kind Hand-back with text after Summary, Checks run and Left.',
  ],
  [
    'The task sits in Waiting',
    'It is blocked, or it waits for a confirmation.',
    'Answer the open question or clear the blocker, then use Resume. It returns to the status it had.',
  ],
  [
    'A message says the task changed',
    'Someone else saved the task after you opened it.',
    'The hub reloads it. Check the new state and repeat your move.',
  ],
]
