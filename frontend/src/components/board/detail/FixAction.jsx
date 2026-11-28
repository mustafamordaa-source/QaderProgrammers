import { api } from '../../../api/client'
import { taskKey } from '../../../lib/constants'

const fixButton =
  'rounded-md border border-series1/50 px-2 py-0.5 text-xs font-medium text-series1 transition hover:bg-series1/10 disabled:opacity-60'

/**
 * The next step that goes with a reason from lib/moveReasons.js: open the
 * Criteria tab on the first open criterion, open the tasks in the way, claim
 * the task, start the hand-back, or reload.
 */
export default function FixAction({ fix, ctx }) {
  const { task, busy, run, showTab, openTask, reload } = ctx
  if (!fix) return null

  if (fix.kind === 'criteria') {
    return (
      <button type="button" className={fixButton} onClick={() => showTab('criteria', { criterion: fix.n ?? null })}>
        {fix.label}
      </button>
    )
  }
  if (fix.kind === 'tasks') {
    return (
      <span className="inline-flex flex-wrap items-center gap-1.5">
        {fix.ids.map((id) => (
          <a
            key={id}
            href={`/t/${id}`}
            className={fixButton}
            onClick={(event) => {
              event.preventDefault()
              openTask(id)
            }}
          >
            {fix.label} {taskKey(id)}
          </a>
        ))}
      </span>
    )
  }
  if (fix.kind === 'claim') {
    return (
      <button
        type="button"
        className={fixButton}
        disabled={busy}
        onClick={() =>
          run(() => api.claim(task.id, { branch: null }), {
            reloadAfter: true,
            success: 'Taken. The task is yours now; pick where it goes next.',
          })
        }
      >
        {fix.label}
      </button>
    )
  }
  if (fix.kind === 'handback') {
    return (
      <button type="button" className={fixButton} onClick={() => showTab('discussion')}>
        {fix.label}
      </button>
    )
  }
  if (fix.kind === 'reload') {
    return (
      <button type="button" className={fixButton} disabled={busy} onClick={() => reload()}>
        {fix.label}
      </button>
    )
  }
  return null
}
