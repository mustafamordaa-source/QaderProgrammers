import assert from 'node:assert/strict'
import { test } from 'node:test'
import {
  answerState,
  answeredLine,
  countsLabel,
  editTimeLeft,
  matchPeople,
  messageAgent,
  plainLine,
  readLine,
  recipientsLine,
} from './messages.js'

const people = (...names) => names.map((name, i) => ({ id: i + 1, name, handle: name.toLowerCase() }))

test('the recipients line stays short', () => {
  assert.equal(recipientsLine({ to_all: true, to: people('Sara') }), 'Everybody')
  assert.equal(recipientsLine({ to: people('Sara') }), 'Sara')
  assert.equal(recipientsLine({ to: people('Sara', 'Omar') }), 'Sara and Omar')
  assert.equal(recipientsLine({ to: people('Sara', 'Omar', 'Lina') }), 'Sara, Omar and Lina')
  assert.equal(recipientsLine({ to: people('Sara', 'Omar', 'Lina', 'Huda') }), 'Sara, Omar and 2 more')
})

test('read and answered counts', () => {
  const receipts = [{ read_at: 'x', answered_at: 'x' }, { read_at: 'x' }, {}]
  assert.equal(readLine(receipts), 'Read by 2 of 3')
  assert.equal(answeredLine(receipts), '1 of 3 answered')
})

test('where the answers stand', () => {
  const to = people('Sara', 'Omar')
  assert.equal(answerState({ mine: false }), 'You answered')
  assert.equal(answerState({ mine: true, to, answered_count: 0 }), 'No answer yet')
  assert.equal(answerState({ mine: true, to, answered_count: 1 }), '1 of 2 answered')
  assert.equal(answerState({ mine: true, to, answered_count: 2 }), 'Answered')
})

test('an agent always shows its name', () => {
  assert.equal(messageAgent({ actor_kind: 'human' }), null)
  assert.equal(messageAgent({ actor_kind: 'agent', agent_name: 'laptop' }), 'agent laptop')
  assert.equal(messageAgent({ actor_kind: 'agent' }), 'agent')
})

test('the list shows words, not Markdown', () => {
  assert.equal(plainLine('## Rule\n\n- **Never** push `main`, see [the page](https://x.y)'), 'Rule Never push main, see the page')
  assert.equal(plainLine('5 - 3 = 2 and snake_case'), '5 - 3 = 2 and snake_case')
  assert.equal(plainLine(null), '')
})

test('the picker leaves out you, the chosen and the inactive, and puts bots last', () => {
  const all = [
    { id: 1, name: 'Bot', handle: 'a-bot', account_type: 'bot' },
    { id: 2, name: 'Sara', handle: 'sara' },
    { id: 3, name: 'Omar', handle: 'omar' },
    { id: 4, name: 'Old', handle: 'old', is_active: false },
    { id: 5, name: 'Me', handle: 'me' },
  ]
  const names = (rows) => rows.map((p) => p.name)
  assert.deepEqual(names(matchPeople(all, '', [], 5)), ['Omar', 'Sara', 'Bot'])
  assert.deepEqual(names(matchPeople(all, '@SAR', [], 5)), ['Sara'])
  assert.deepEqual(names(matchPeople(all, '', [all[1]], 5)), ['Omar', 'Bot'])
})

test('the menu number has words for a screen reader', () => {
  assert.equal(countsLabel({ unread: 2, waiting: 1 }), '2 unread, 1 waits for your answer')
  assert.equal(countsLabel({ unread: 0, waiting: 2 }), '2 wait for your answer')
  assert.equal(countsLabel(), '')
})

test('the time left to edit', () => {
  const now = Date.parse('2026-01-01T10:00:00Z')
  assert.equal(editTimeLeft({ can_edit: true, editable_until: '2026-01-01T10:01:00' }, now), 60_000)
  assert.equal(editTimeLeft({ can_edit: true, editable_until: '2026-01-01T09:00:00' }, now), 0)
  assert.equal(editTimeLeft({ can_edit: false, editable_until: '2026-01-01T10:01:00' }, now), 0)
})
