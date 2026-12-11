// Run with `npm test` (node --test). Pure functions only: no DOM, no network.
import assert from 'node:assert/strict'
import { test } from 'node:test'

import { groupSeats, isParked, seatLine, stateTone } from './fleet.js'

test('groupSeats: servers A to Z, roles in work order, seats by name', () => {
  const groups = groupSeats([
    { name: 'video-decider', server: 'gpu-1', role: 'video-decider' },
    { name: 'd', server: 'cs', role: 'reviewer' },
    { name: 'b', server: 'cs', role: 'worker-be' },
    { name: 'a', server: 'cs', role: 'worker-be' },
    { name: 'x', server: 'cs', role: 'figure-job' },
    { name: 'h', server: 'cs', role: 'worker-fe' },
  ])
  assert.deepEqual(groups.map((g) => g.server), ['cs', 'gpu-1'])
  assert.deepEqual(groups[0].roles.map((r) => r.role), ['worker-be', 'worker-fe', 'reviewer', 'figure-job'])
  assert.deepEqual(groups[0].roles[0].seats.map((s) => s.name), ['a', 'b'])
})

test('groupSeats: empty and missing fields', () => {
  assert.deepEqual(groupSeats(null), [])
  assert.deepEqual(groupSeats([{ name: 'q' }]), [{ server: '?', roles: [{ role: '?', seats: [{ name: 'q' }] }] }])
})

test('stateTone, isParked, seatLine', () => {
  assert.equal(stateTone('run'), 'good')
  assert.equal(stateTone('ABSENT'), 'critical')
  assert.equal(stateTone('timer'), 'muted')
  assert.equal(isParked('default(park)'), true)
  assert.equal(isParked('default'), false)
  assert.equal(seatLine({ role: 'worker-be', mode: 'max' }), 'worker-be · max')
  assert.equal(seatLine(null), '')
})
