// The move rules here match the server's. moveRules.server.json is written by
// backend/export_move_rules.py from backend/app/transitions.py; a backend test
// fails when that file is stale, and this one fails when the JS differs from it.
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { test } from 'node:test'

import {
  ALLOWED_TRANSITIONS,
  CLOSED,
  LEADER_ONLY_MOVES,
  LEADER_ONLY_TARGETS,
  PARKABLE,
  PARKING,
  allowedTargets,
  reachableTargets,
} from './constants.js'
import { moveBlock } from './moveReasons.js'

const server = JSON.parse(readFileSync(new URL('./moveRules.server.json', import.meta.url), 'utf8'))

const sorted = (items) => [...items].sort()
const USERS = {
  leader: { id: 1, roles: ['lead'] },
  member: { id: 2, roles: ['member'] },
  viewer: { id: 3, roles: ['viewer'] },
}
const name = (c) => `${c.status} (resume ${c.resume_status}) as ${c.role}, worker ${c.worker}`

test('the rule tables equal the server tables', () => {
  assert.deepEqual(sorted(Object.keys(ALLOWED_TRANSITIONS)), sorted(server.statuses))
  for (const status of server.statuses) {
    assert.deepEqual(sorted(ALLOWED_TRANSITIONS[status]), sorted(server.allowed_transitions[status]), status)
  }
  assert.deepEqual(sorted(PARKABLE), sorted(server.parkable))
  assert.deepEqual(sorted(PARKING), sorted(server.parking))
  assert.deepEqual(sorted(CLOSED), sorted(server.closed))
  assert.deepEqual(sorted(LEADER_ONLY_TARGETS), sorted(server.leader_only_targets))
  assert.deepEqual(sorted(LEADER_ONLY_MOVES), sorted(server.leader_only_moves))
})

test('reachableTargets equals what the server accepts from a leader', () => {
  const cases = server.cases.filter((c) => c.role === 'leader' && c.worker)
  assert.ok(cases.length >= server.statuses.length)
  for (const c of cases) {
    assert.deepEqual(sorted(reachableTargets(c.status, c.resume_status)), sorted(c.targets), name(c))
  }
})

test('allowedTargets equals the server for every status, role, worker and resume case', () => {
  assert.ok(server.cases.length > 0)
  for (const c of server.cases) {
    const task = { id: 10, status: c.status, resume_status: c.resume_status }
    assert.deepEqual(sorted(allowedTargets(task, USERS[c.role], c.worker)), sorted(c.targets), name(c))
  }
})

test('moveBlock leaves open the same moves the server accepts', () => {
  for (const c of server.cases) {
    const user = USERS[c.role]
    const task = {
      id: 10,
      status: c.status,
      resume_status: c.resume_status,
      assignee_1_id: c.worker ? user.id : 99,
      assignee_2_id: null,
      criteria_open: 0,
      children_open: 0,
      blocked_by: [],
    }
    const open = server.statuses.filter((target) => moveBlock(task, user, target) === null)
    assert.deepEqual(sorted(open), sorted(c.targets), name(c))
  }
})
