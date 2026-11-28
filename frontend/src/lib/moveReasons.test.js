// Run with `npm test` (node --test). Pure functions only: no DOM, no network.
import assert from 'node:assert/strict'
import { test } from 'node:test'

import { BOARD_COLUMNS } from './constants.js'
import {
  MOVE_RULES,
  assignBlockReason,
  closedLine,
  columnBlockReason,
  commentRule,
  editBlockReason,
  groupBlocks,
  moveBlock,
  moveLabel,
  moveOptions,
  refusalFix,
  splitBlockReason,
  subtaskBlockReason,
  waitingLine,
} from './moveReasons.js'
import { dropBlockReason, dropTarget, targetsFor } from '../components/board/boardLayout.js'

const lead = { id: 1, roles: ['lead'] }
const member = { id: 2, roles: ['member'] }
const other = { id: 3, roles: ['member'] }
const viewer = { id: 4, roles: ['viewer'] }

const column = (key) => BOARD_COLUMNS.find((c) => c.key === key)

function task(extra = {}) {
  return {
    id: 10,
    status: 'in_progress',
    assignee_1_id: member.id,
    assignee_2_id: null,
    criteria_open: 0,
    children_open: 0,
    blocked_by: [],
    ...extra,
  }
}

test('an open move has no block', () => {
  assert.equal(moveBlock(task(), member, 'in_review'), null)
  assert.equal(moveBlock(task(), member, 'blocked'), null)
  assert.equal(moveBlock(task({ status: 'in_review' }), lead, 'done'), null)
})

test('open criteria lock In review and point at the first open criterion', () => {
  const t = task({
    criteria_open: 2,
    criteria: [
      { n: 1, state: 'met' },
      { n: 2, state: 'open' },
      { n: 3, state: 'open' },
    ],
  })
  const block = moveBlock(t, member, 'in_review')
  assert.equal(block.code, 'criteria_open')
  assert.match(block.reason, /^Close its 2 open acceptance criteria first/)
  assert.deepEqual(block.fix, { kind: 'criteria', label: 'Open criteria', n: 2 })
  // One criterion reads in the singular.
  assert.match(moveBlock(task({ criteria_open: 1 }), member, 'in_review').reason, /1 open acceptance criterion first/)
  // A lead meets the same rule on the way to Done.
  assert.equal(moveBlock({ ...t, status: 'in_review' }, lead, 'done').code, 'criteria_open')
})

test('the subtask case: only parking stays open while criteria are open', () => {
  const t = task({ parent_id: 5, criteria_open: 3 })
  const open = moveOptions(t, member)
    .filter((option) => !option.block)
    .map((option) => option.status)
  assert.deepEqual(open.sort(), ['blocked', 'needs_confirm', 'to_do'])
  const review = moveOptions(t, member).find((option) => option.status === 'in_review')
  assert.equal(review.block.fix.kind, 'criteria')
})

test('open subtasks lock Done and link to each of them', () => {
  const t = task({
    status: 'in_review',
    children_open: 2,
    children: [
      { id: 21, status: 'in_progress' },
      { id: 22, status: 'done' },
      { id: 23, status: 'to_do' },
    ],
  })
  const block = moveBlock(t, lead, 'done')
  assert.equal(block.code, 'subtasks_open')
  assert.equal(block.reason, 'Subtasks still open: #21, #23. Close them first.')
  assert.deepEqual(block.fix.ids, [21, 23])
  // A board card knows the count only.
  const card = moveBlock(task({ status: 'in_review', children_open: 1 }), lead, 'done')
  assert.equal(card.reason, '1 subtask is still open. Close it first.')
  assert.equal(card.fix, null)
})

test('subtasks come before criteria, as on the server', () => {
  const t = task({ status: 'in_review', children_open: 1, criteria_open: 1 })
  assert.equal(moveBlock(t, lead, 'done').code, 'subtasks_open')
})

test('lead-only moves say who to ask', () => {
  assert.match(moveBlock(task({ status: 'in_review' }), member, 'done').reason, /Only a lead can move it to Done/)
  assert.match(moveBlock(task(), member, 'dropped').reason, /Only a lead can drop a task/)
  assert.equal(moveBlock(task({ status: 'backlog' }), member, 'to_do').code, 'lead_plans')
  assert.equal(moveBlock(task({ status: 'to_do' }), member, 'backlog').code, 'lead_plans')
  assert.equal(moveBlock(task({ status: 'in_review' }), member, 'in_progress').code, 'lead_review')
  // The role rule comes before the criteria rule, as in check_transition.
  assert.equal(moveBlock(task({ status: 'in_review', criteria_open: 2 }), member, 'done').code, 'lead_only')
})

test('someone who is not on the task is told to claim or to ask', () => {
  const claimable = task({ claimable: true })
  const block = moveBlock(claimable, other, 'in_review')
  assert.equal(block.code, 'not_worker')
  assert.equal(block.fix.kind, 'claim')
  const held = task({ claimable: false, claim_block: 'not_pool', claim_block_text: 'Assigned to someone else' })
  const refused = moveBlock(held, other, 'in_review')
  assert.equal(refused.fix, null)
  assert.match(refused.reason, /You cannot claim it now: Assigned to someone else\. Ask a lead to assign you\./)
})

test('the holder of a live claim on an open task may move it', () => {
  const soon = new Date(Date.now() + 3600_000).toISOString()
  const t = task({ assignee_1_id: null, pool: true, claimed_by: other.id, claim_expires_at: soon })
  assert.equal(moveBlock(t, other, 'in_review'), null)
  const stale = { ...t, claim_expires_at: new Date(Date.now() - 1000).toISOString(), claimable: true }
  assert.equal(moveBlock(stale, other, 'in_review').code, 'not_worker')
})

test('viewers get one plain line', () => {
  assert.equal(moveBlock(task(), viewer, 'in_review').reason, 'Viewer accounts are read-only.')
})

test('an open blocker locks a start but not a send-back', () => {
  const t = task({ status: 'to_do', blocked_by: [7, 8] })
  const block = moveBlock(t, member, 'in_progress')
  assert.equal(block.reason, 'Blocked by open task #7, #8. Finish or unlink it first.')
  assert.deepEqual(block.fix.ids, [7, 8])
  assert.equal(moveBlock(task({ status: 'in_review', blocked_by: [7] }), lead, 'in_progress'), null)
})

test('an agent needs a hand-back before review; a person does not', () => {
  assert.equal(moveBlock(task(), member, 'in_review', { actor: 'agent' }).code, 'handback')
  assert.equal(moveBlock(task(), member, 'in_review', { actor: 'agent', hasHandback: true }), null)
  assert.equal(moveBlock(task(), member, 'in_review'), null)
})

test('closed tasks and jumps the workflow has no arrow for', () => {
  assert.equal(moveBlock(task({ status: 'done' }), lead, 'in_progress').reason, 'Done tasks stay in Done.')
  assert.match(moveBlock(task({ status: 'dropped' }), lead, 'to_do').reason, /Dropped tasks stay closed/)
  assert.equal(moveBlock(task({ status: 'to_do' }), lead, 'done').reason, 'To do tasks cannot go straight to Done.')
  assert.deepEqual(moveOptions(task({ status: 'done' }), lead), [])
  assert.equal(closedLine(task({ status: 'done' })), 'Done tasks stay in Done.')
  assert.equal(closedLine(task()), null)
})

test('a parked task says what Waiting means and where it returns to', () => {
  const blocked = task({ status: 'blocked', resume_status: 'in_progress' })
  assert.equal(waitingLine(blocked), 'Waiting: blocked. It returns to In progress when someone resumes it.')
  assert.match(waitingLine(task({ status: 'needs_confirm', resume_status: 'to_do' })), /returns to To do once every open question/)
  assert.equal(waitingLine(task()), null)
  assert.equal(moveLabel(blocked, 'in_progress', false), 'Resume: In progress')
  assert.match(moveBlock(blocked, member, 'in_review').reason, /Resume it to In progress first/)
  assert.equal(moveBlock(blocked, member, 'in_progress'), null)
})

test('comment rules and labels', () => {
  assert.equal(commentRule('in_progress', 'dropped'), 'required')
  assert.equal(commentRule('in_review', 'in_progress'), 'required')
  assert.equal(commentRule('in_progress', 'blocked'), 'optional')
  assert.equal(commentRule('in_progress', 'in_review'), null)
  assert.equal(moveLabel(task({ status: 'in_review' }), 'done', true), 'Approve & close')
  assert.equal(moveLabel(task(), 'in_review', false), 'In review')
  // Work claimed from the backlog goes back there: the button says so.
  const claimed = (from) =>
    task({ events: [{ id: 1, event_type: 'status_changed', from_status: from, to_status: 'in_progress', comment: 'Claimed' }] })
  assert.equal(moveLabel(claimed('backlog'), 'to_do', false), 'Back to Backlog')
  assert.equal(moveLabel(claimed('backlog'), 'to_do', true), 'To do')
  assert.equal(moveLabel(claimed('to_do'), 'to_do', false), 'To do')
  assert.equal(moveLabel(task(), 'to_do', false), 'To do')
})

test('blocked moves with one reason share one line', () => {
  const groups = groupBlocks(moveOptions(task({ claimable: true }), other))
  assert.equal(groups.length, 2)
  // Dropped is a lead's move; the rest wait on a claim.
  assert.deepEqual(groups.find((g) => g.code === 'lead_only').statuses, ['dropped'])
  assert.deepEqual(groups.find((g) => g.code === 'not_worker').statuses.sort(), [
    'blocked',
    'in_review',
    'needs_confirm',
    'to_do',
  ])
})

test('the board drag and the task view give the same words', () => {
  const t = task({ criteria_open: 2 })
  const targets = targetsFor(t, member)
  assert.equal(dropTarget(column('in_review'), t, targets), null)
  assert.equal(dropBlockReason(column('in_review'), t, targets, member), moveBlock(t, member, 'in_review').reason)
  assert.equal(dropBlockReason(column('done'), t, targets, member), 'In progress tasks cannot go straight to Done.')
  // A legal drop and the home column have nothing to say.
  assert.equal(dropBlockReason(column('to_do'), t, targets, member), null)
  assert.equal(dropBlockReason(column('in_progress'), t, targets, member), null)
  assert.equal(dropBlockReason(column('waiting'), t, targets, member), null)
})

test('the board explains comment moves, strangers and leads-only columns', () => {
  const review = task({ status: 'in_review' })
  assert.equal(
    columnBlockReason(column('in_progress'), review, lead, false),
    'Moving it to In progress needs a comment. Open the task and do it there.',
  )
  assert.match(dropBlockReason(column('done'), review, targetsFor(review, member), member), /Only a lead can move it to Done/)
  const theirs = task({ claimable: false })
  assert.match(dropBlockReason(column('in_review'), theirs, targetsFor(theirs, other), other), /Only the people on this task/)
  const done = task({ status: 'done' })
  assert.equal(dropBlockReason(column('in_progress'), done, [], lead), 'Done tasks stay in Done.')
})

test('a server refusal maps to its next step', () => {
  const t = task({ criteria: [{ n: 4, state: 'open' }] })
  assert.deepEqual(
    refusalFix('Acceptance criteria still open: 4. Mark each met (with evidence) or dropped first.', t),
    { kind: 'criteria', label: 'Open criteria', n: 4 },
  )
  assert.deepEqual(refusalFix('Subtasks still open: #21, #23').ids, [21, 23])
  assert.deepEqual(refusalFix('Blocked by open task #7. Finish or unlink it first.').ids, [7])
  assert.equal(refusalFix("Post a hand-back comment (kind 'handback') before moving the task to review.").kind, 'handback')
  assert.equal(refusalFix('Task changed since you read it (your version 3, now 4). Read it again and retry.'), null)
  assert.equal(refusalFix('Evidence is required to mark a criterion met: the command and its result').kind, 'criteria')
  assert.equal(refusalFix('Something else'), null)
  assert.equal(refusalFix(null), null)
})

test('assign, edit, subtask and split say why they are closed', () => {
  assert.equal(assignBlockReason(task({ can_assign: true }), member), null)
  assert.equal(assignBlockReason(task({ can_assign: false }), lead), null)
  assert.match(assignBlockReason(task({ can_assign: false, restricted: true }), other), /Restricted work/)
  assert.match(assignBlockReason(task({ can_assign: false, assign_only: true }), other), /A lead assigns this one/)
  assert.match(assignBlockReason(task({ can_assign: false }), other), /Someone else is assigned/)
  assert.equal(assignBlockReason(task({ can_assign: false, status: 'proposed' }), other), 'A proposed task cannot be assigned.')
  assert.equal(assignBlockReason(task({ can_assign: false }), viewer), 'Viewer accounts cannot assign tasks.')

  assert.equal(editBlockReason(task(), member), null)
  assert.match(editBlockReason(task({ claimable: true }), other), /Claim it first/)
  assert.match(editBlockReason(task({ claimable: false }), other), /Ask a lead to assign you/)

  assert.equal(subtaskBlockReason(task(), member), null)
  assert.match(subtaskBlockReason(task({ parent_id: 5 }), member), /This is a subtask/)
  assert.match(subtaskBlockReason(task({ status: 'done' }), member), /closed/)
  assert.match(splitBlockReason(task({ status: 'proposed' }), lead), /accept this proposal/)
  assert.match(splitBlockReason(task({ claimable: false }), other), /Only the people on this task can split it/)
  assert.equal(splitBlockReason(task(), member), null)
})

test('the texts keep the house style: no em dashes, three cells per guide row', () => {
  for (const row of MOVE_RULES) {
    assert.equal(row.length, 3)
    for (const cell of row) assert.ok(!cell.includes('—'), cell)
  }
  const samples = [
    moveBlock(task({ criteria_open: 1 }), member, 'in_review'),
    moveBlock(task(), member, 'dropped'),
    moveBlock(task({ claimable: true }), other, 'in_review'),
  ]
  for (const block of samples) assert.ok(!block.reason.includes('—'))
})
