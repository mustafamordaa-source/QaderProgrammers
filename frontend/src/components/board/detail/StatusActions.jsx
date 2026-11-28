import { useState } from 'react'
import { api } from '../../../api/client'
import { STATUS_LABELS } from '../../../lib/constants'
import {
  closedLine,
  groupBlocks,
  moveLabel,
  moveOptions,
  waitingLine,
} from '../../../lib/moveReasons'
import { LockIcon } from '../BoardIcons'
import FixAction from './FixAction'
import { dangerButton, inputClass, primaryButton, secondaryButton, sectionTitle } from './ui'

function buttonClass(task, target, isLead) {
  if (target === 'dropped') return dangerButton
  if (isLead && task.status === 'in_review') {
    if (target === 'done') {
      return 'rounded-lg bg-good px-3.5 py-1.5 text-sm font-medium text-white transition hover:opacity-90 disabled:opacity-60'
    }
    if (target === 'in_progress') return dangerButton
  }
  return 'rounded-lg border border-hairline px-3.5 py-1.5 text-sm font-medium transition hover:border-series1 hover:text-series1 disabled:opacity-60'
}

// A move that is closed to this person: still focusable, so the reason under
// the buttons reaches keyboard and screen-reader users too.
const lockedClass =
  'inline-flex cursor-not-allowed items-center gap-1.5 rounded-lg border border-dashed border-hairline px-3.5 py-1.5 text-sm font-medium text-ink-muted'

const PROMPTS = {
  dropped: 'Why is this task being dropped?',
  in_progress: 'What needs to change before this comes back to review?',
  blocked: 'What is it blocked on? (optional)',
  needs_confirm: 'What needs confirming? (optional)',
}

/**
 * Every status the task can reach from here. A move that is closed to you
 * stays on screen, locked, with one line on why and the next step beside it.
 * The words come from lib/moveReasons.js, the same ones the board drag shows.
 */
export default function StatusActions({ ctx }) {
  const { task, user, isLead, isReadOnly, busy, run } = ctx
  const [pending, setPending] = useState(null)
  const [comment, setComment] = useState('')

  const options = moveOptions(task, user)
  if (options.length === 0) {
    const line = closedLine(task)
    return line ? <p className="mt-4 text-xs text-ink-muted">{line}</p> : null
  }
  const groups = groupBlocks(options)
  const waiting = waitingLine(task)
  const whyId = (status) => {
    const index = groups.findIndex((group) => group.statuses.includes(status))
    return index === -1 ? undefined : `move-why-${task.id}-${index}`
  }

  // A viewer never moves anything: one line says so, without a row of locks.
  if (isReadOnly) {
    return (
      <div className="mt-4 space-y-1 text-xs text-ink-muted">
        {waiting && <p>{waiting}</p>}
        <p>Viewer accounts are read-only. Ask an admin for the member role to move tasks.</p>
      </div>
    )
  }

  function move(target, text) {
    return run(() =>
      api.changeStatus(task.id, {
        status: target,
        comment: text?.trim() || null,
        expectedVersion: task.version,
      }),
    )
  }

  async function choose(option) {
    if (option.block) return
    if (option.comment) {
      setPending(option)
      setComment('')
      return
    }
    await move(option.status)
  }

  async function submit(event) {
    event.preventDefault()
    if (await move(pending.status, comment)) {
      setPending(null)
      setComment('')
    }
  }

  const questions = task.open_questions ?? 0

  return (
    <div className="mt-4 rounded-lg border border-hairline p-3">
      <h4 className={sectionTitle}>
        {isLead && task.status === 'in_review' ? 'Review decision' : 'Move to'}
      </h4>
      {waiting && (
        <p className="mt-1.5 text-xs text-ink-secondary">
          {waiting}
          {questions > 0 && ` ${questions} open question${questions === 1 ? '' : 's'}: see the Discussion tab.`}
        </p>
      )}
      <div className="mt-2 flex flex-wrap gap-2">
        {options.map((option) =>
          option.block ? (
            <button
              key={option.status}
              type="button"
              aria-disabled="true"
              aria-describedby={whyId(option.status)}
              onClick={(event) => event.preventDefault()}
              className={lockedClass}
            >
              <LockIcon className="h-3 w-3" />
              {moveLabel(task, option.status, isLead).replace('…', '')}
            </button>
          ) : (
            <button
              key={option.status}
              type="button"
              disabled={busy}
              onClick={() => choose(option)}
              className={buttonClass(task, option.status, isLead)}
            >
              {moveLabel(task, option.status, isLead)}
            </button>
          ),
        )}
      </div>

      {groups.length > 0 && (
        <ul className="mt-2.5 space-y-1.5" aria-label="Why some moves are locked">
          {groups.map((group, index) => (
            <li
              key={group.reason}
              id={`move-why-${task.id}-${index}`}
              className="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-ink-secondary"
            >
              <span>
                <span className="font-medium text-ink">
                  {group.statuses.map((status) => STATUS_LABELS[status] ?? status).join(', ')}:
                </span>{' '}
                <span dir="auto">{group.reason}</span>
              </span>
              <FixAction fix={group.fix} ctx={ctx} />
            </li>
          ))}
        </ul>
      )}

      {pending && (
        <form onSubmit={submit} className="mt-3">
          <label className="block text-sm font-medium" htmlFor="move-comment">
            {PROMPTS[pending.status] ?? `Comment for ${STATUS_LABELS[pending.status]}`}
          </label>
          <textarea
            id="move-comment"
            rows={3}
            dir="auto"
            autoFocus
            required={pending.comment === 'required'}
            value={comment}
            onChange={(event) => setComment(event.target.value)}
            placeholder={
              pending.comment === 'required' ? 'Required. This goes into the task history.' : 'Optional.'
            }
            className={inputClass}
          />
          <div className="mt-2 flex justify-end gap-2">
            <button type="button" onClick={() => setPending(null)} className={secondaryButton}>
              Cancel
            </button>
            <button
              type="submit"
              disabled={busy || (pending.comment === 'required' && !comment.trim())}
              className={pending.status === 'dropped' || pending.status === 'in_progress' ? dangerButton : primaryButton}
            >
              {moveLabel(task, pending.status, isLead).replace('…', '')}
            </button>
          </div>
        </form>
      )}
    </div>
  )
}
