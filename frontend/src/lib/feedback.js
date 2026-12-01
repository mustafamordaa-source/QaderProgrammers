import { useEffect, useState } from 'react'
import { api } from '../api/client'

// The feedback board. Mirrors FeedbackType and FeedbackStatus in backend/app/models.py.
export const FEEDBACK_TYPES = ['suggestion', 'bug', 'request', 'question']

export const FEEDBACK_TYPE_LABELS = {
  suggestion: 'Suggestion',
  bug: 'Bug',
  request: 'Request',
  question: 'Question',
}

export const FEEDBACK_TYPE_STYLES = {
  suggestion: 'border-series1/40 text-series1',
  bug: 'border-critical/40 bg-critical/5 text-critical',
  request: 'border-series3/40 text-series3',
  question: 'border-series2/40 text-series2',
}

export const FEEDBACK_STATUSES = ['new', 'seen', 'planned', 'done', 'declined', 'duplicate']

export const FEEDBACK_STATUS_LABELS = {
  new: 'New',
  seen: 'Seen',
  planned: 'Planned',
  done: 'Done',
  declined: 'Declined',
  duplicate: 'Duplicate',
}

export const FEEDBACK_STATUS_STYLES = {
  new: 'border-series1/40 text-series1',
  seen: 'border-hairline text-ink-secondary',
  planned: 'border-series3/40 text-series3',
  done: 'border-good/40 text-good',
  declined: 'border-hairline text-ink-muted',
  duplicate: 'border-hairline text-ink-muted',
}

// The list's state tabs. Mirrors STATE_FILTERS in backend/app/routers/feedback.py.
export const FEEDBACK_STATES = [
  { value: 'open', label: 'Open' },
  { value: 'done', label: 'Done' },
  { value: 'declined', label: 'Declined' },
  { value: 'all', label: 'All' },
]

export const FEEDBACK_SORTS = [
  { value: 'votes', label: 'Most votes' },
  { value: 'new', label: 'Newest' },
  { value: 'answered', label: 'Recently answered' },
]

// The task kind a post becomes. Mirrors TASK_KIND in backend/app/routers/feedback.py.
export const FEEDBACK_TASK_KIND = { bug: 'bug', suggestion: 'feature', request: 'feature', question: 'chore' }

// Token scopes for the board. Mirrors FEEDBACK_SCOPES in backend/app/deps.py.
export const FEEDBACK_SCOPES = ['feedback:read', 'feedback:write']

export function feedbackKey(id) {
  return `F-${id}`
}

export function feedbackPath(id) {
  return `/team-feedback?f=${id}`
}

/** "Ali" for a person, "Ali's agent (laptop-claude)" for an agent. */
export function feedbackAuthor(row) {
  const name = row?.author?.name ?? 'Someone'
  if (row?.actor_kind !== 'agent') return name
  return row.agent_name ? `${name}’s agent (${row.agent_name})` : `${name}’s agent`
}

// One answer per signed-in person per page load; a switch flipped by an admin
// shows after a reload (the admin's own page reads it fresh).
const cache = new Map()

/**
 * May this person see the feedback board? Admins always; everyone else once an
 * admin has shown it to the team. False while the hub has not answered.
 */
export function useFeedbackVisible(user, isAdmin) {
  const [visible, setVisible] = useState(false)
  const userId = user?.id
  useEffect(() => {
    if (!userId || isAdmin) return undefined
    let live = true
    if (!cache.has(userId)) {
      cache.set(
        userId,
        api.feedbackVisibility().then(
          (r) => !!r?.visible,
          () => {
            cache.delete(userId)
            return false
          },
        ),
      )
    }
    cache.get(userId).then((value) => live && setVisible(value))
    return () => {
      live = false
    }
  }, [userId, isAdmin])
  return Boolean(userId) && (isAdmin || visible)
}
