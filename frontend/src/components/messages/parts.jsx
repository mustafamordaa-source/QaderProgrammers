import { answerState } from '../../lib/messages'
import { ActorBadge } from '../Badges'

const pill = 'inline-flex shrink-0 items-center rounded-full border px-2 py-0.5 text-[11px] font-medium'

/** A person's name, always with the agent's name beside it when an agent wrote. */
export function Author({ row, className = '' }) {
  return (
    <span className="inline-flex min-w-0 max-w-full flex-wrap items-center gap-1.5">
      <span dir="auto" className={`min-w-0 max-w-full break-words ${className}`}>{row.author.name}</span>
      {row.actor_kind === 'agent' && <ActorBadge kind="agent" agent={row.agent_name} />}
    </span>
  )
}

/** The one word that matters about a thread: it waits for you, it is closed, or what the sender asked for. */
export function ThreadState({ thread, showInfo = false }) {
  if (thread.waiting) {
    return <span className={`${pill} border-warning bg-warning text-black`}>Waits for your answer</span>
  }
  if (thread.closed_at) return <span className={`${pill} border-hairline text-ink-muted`}>Closed</span>
  if (thread.needs_answer) {
    return <span className={`${pill} border-hairline text-ink-secondary`}>{answerState(thread)}</span>
  }
  return showInfo ? <span className={`${pill} border-hairline text-ink-secondary`}>For information</span> : null
}

export function ErrorLine({ children, onRetry }) {
  return (
    <div role="alert" className="flex flex-wrap items-center gap-3 rounded-lg border border-critical px-3 py-2 text-sm text-critical">
      <span dir="auto" className="min-w-0 flex-1">{children}</span>
      {onRetry && (
        <button type="button" onClick={onRetry} className="font-medium underline underline-offset-2">
          Try again
        </button>
      )}
    </div>
  )
}
