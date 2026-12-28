// Messages: a note to people without a task. Mirrors backend/app/routers/messages.py.

export const MESSAGE_FILTERS = [
  { value: 'all', label: 'All' },
  { value: 'waiting', label: 'Needs my answer' },
  { value: 'sent', label: 'Sent by me' },
]

// Never ticked for you on a new token. Mirrors MESSAGE_SCOPES in backend/app/deps.py.
export const MESSAGE_SCOPES = ['messages:read', 'messages:write']

export const MESSAGE_SUBJECT_MAX = 200
export const MESSAGE_BODY_MAX = 20_000

export function messagePath(id) {
  return `/team-messages?m=${id}`
}

/** Who wrote it: the person's name, and the agent's name when an agent did. */
export function messageAgent(row) {
  if (row?.actor_kind !== 'agent') return null
  return row.agent_name ? `agent ${row.agent_name}` : 'agent'
}

/** "Everybody", or the first names and how many more: "Sara, Omar and 2 more". */
export function recipientsLine(thread, most = 2) {
  if (thread.to_all) return 'Everybody'
  const names = (thread.to ?? []).map((p) => p.name)
  if (names.length <= most + 1) {
    return names.length > 1 ? `${names.slice(0, -1).join(', ')} and ${names[names.length - 1]}` : (names[0] ?? '')
  }
  return `${names.slice(0, most).join(', ')} and ${names.length - most} more`
}

/** "Read by 3 of 4". */
export function readLine(receipts) {
  return `Read by ${receipts.filter((r) => r.read_at).length} of ${receipts.length}`
}

/** "2 of 4 answered", for a message that needs an answer. */
export function answeredLine(receipts) {
  return `${receipts.filter((r) => r.answered_at).length} of ${receipts.length} answered`
}

/** Where a message that needs an answer stands, when it does not wait for you. */
export function answerState(thread) {
  if (!thread.mine) return 'You answered'
  if (!thread.answered_count) return 'No answer yet'
  const all = thread.to.length
  return thread.answered_count === all ? 'Answered' : `${thread.answered_count} of ${all} answered`
}

/** One line of plain text from Markdown, for the list. */
export function plainLine(text) {
  return (text ?? '')
    .replace(/```\w*/g, ' ')
    .replace(/!?\[([^\]]*)\]\([^)]*\)/g, '$1')
    .replace(/^\s*(?:#{1,6}|>|[-*+]|\d+[.)])\s+/gm, '')
    .replace(/\*\*|__|`/g, '')
    .replace(/\s+/g, ' ')
    .trim()
}

/** People and bots that match the search, people first. `chosen` are left out. */
export function matchPeople(people, query, chosen, selfId) {
  const q = query.trim().toLowerCase().replace(/^@/, '')
  const taken = new Set(chosen.map((p) => p.id))
  return (people ?? [])
    .filter((p) => p.id !== selfId && p.is_active !== false && !taken.has(p.id))
    .filter((p) => !q || p.name.toLowerCase().includes(q) || (p.handle ?? '').toLowerCase().includes(q))
    .sort(
      (a, b) =>
        Number(a.account_type === 'bot') - Number(b.account_type === 'bot') || a.name.localeCompare(b.name),
    )
}

/** What the number beside "Messages" says to a screen reader. */
export function countsLabel({ unread = 0, waiting = 0 } = {}) {
  const parts = []
  if (unread) parts.push(`${unread} unread`)
  if (waiting) parts.push(`${waiting} ${waiting === 1 ? 'waits' : 'wait'} for your answer`)
  return parts.join(', ')
}

/** Milliseconds left to edit a text, 0 when the time is over. */
export function editTimeLeft(text, now = Date.now()) {
  if (!text?.can_edit || !text.editable_until) return 0
  const stamp = /[Zz]|[+-]\d{2}:?\d{2}$/.test(text.editable_until) ? text.editable_until : `${text.editable_until}Z`
  return Math.max(0, new Date(stamp).getTime() - now)
}
