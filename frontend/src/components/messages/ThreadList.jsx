import { formatDateTime, formatRelative } from '../../lib/format'
import { plainLine, recipientsLine } from '../../lib/messages'
import { Author, ThreadState } from './parts'

function Row({ thread, selected, onOpen }) {
  const { preview, unread } = thread
  return (
    <li>
      <button
        type="button"
        onClick={() => onOpen(thread.id)}
        aria-current={selected ? 'true' : undefined}
        className={`flex w-full items-start gap-2 border-s-[3px] px-3 py-3 text-start transition hover:bg-surface-raised ${
          selected ? 'bg-surface-raised' : ''
        } ${thread.waiting ? 'border-warning' : selected ? 'border-series1' : 'border-transparent'}`}
      >
        <span aria-hidden="true" className={`mt-1.5 h-2 w-2 shrink-0 rounded-full ${unread ? 'bg-series1' : ''}`} />
        <span className="min-w-0 flex-1">
          <span className="flex items-start gap-2 text-xs text-ink-secondary">
            <span className="min-w-0 flex-1">
              {thread.mine ? (
                <>
                  To <span dir="auto" className="break-words">{recipientsLine(thread)}</span>
                  {thread.actor_kind === 'agent' && <span dir="auto"> · by your agent {thread.agent_name}</span>}
                </>
              ) : (
                <Author row={thread} className={unread ? 'font-medium text-ink' : ''} />
              )}
            </span>
            <time dateTime={thread.last_at} title={formatDateTime(thread.last_at)} className="shrink-0 text-ink-muted">
              {formatRelative(thread.last_at)}
            </time>
          </span>
          <span
            dir="auto"
            className={`mt-0.5 line-clamp-2 text-sm [overflow-wrap:anywhere] ${unread ? 'font-semibold' : ''}`}
          >
            {thread.subject}
          </span>
          {preview && (
            <span dir="auto" className="mt-0.5 line-clamp-1 text-xs text-ink-muted [overflow-wrap:anywhere]">
              {thread.replies_count > 0 && `${preview.author.name}: `}
              {plainLine(preview.text)}
            </span>
          )}
          <span className="mt-1.5 flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-ink-muted empty:hidden">
            <ThreadState thread={thread} />
            {thread.mine && <span>Read by {thread.read_count} of {thread.to.length}</span>}
            {thread.replies_count > 0 && (
              <span>{thread.replies_count} {thread.replies_count === 1 ? 'reply' : 'replies'}</span>
            )}
          </span>
          {unread && <span className="sr-only">Unread</span>}
        </span>
      </button>
    </li>
  )
}

export default function ThreadList({ threads, selectedId, onOpen }) {
  return (
    <ul className="divide-y divide-hairline">
      {threads.map((thread) => (
        <Row key={thread.id} thread={thread} selected={thread.id === selectedId} onOpen={onOpen} />
      ))}
    </ul>
  )
}
