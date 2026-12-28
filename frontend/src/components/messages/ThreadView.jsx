import { useCallback, useEffect, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { api } from '../../api/client'
import { STATUS_LABELS } from '../../lib/constants'
import { formatDateTime, formatRelative } from '../../lib/format'
import {
  MESSAGE_BODY_MAX,
  MESSAGE_SUBJECT_MAX,
  answeredLine,
  editTimeLeft,
  readLine,
  recipientsLine,
} from '../../lib/messages'
import { inputClass, linkButton, primaryButton, secondaryButton } from '../board/detail/ui'
import WithPreview, { RichText } from '../MarkdownPreview'
import { Author, ErrorLine, ThreadState } from './parts'

const REFRESH_MS = 30_000

/** For the sender: "Read by 3 of 4", which opens to names and times. */
function Receipts({ thread }) {
  const { receipts } = thread
  return (
    <details className="rounded-lg border border-hairline text-sm">
      <summary className="cursor-pointer px-3 py-2 font-medium">
        {readLine(receipts)}
        {thread.needs_answer && <span className="font-normal text-ink-secondary"> · {answeredLine(receipts)}</span>}
      </summary>
      <ul className="max-h-64 divide-y divide-hairline overflow-y-auto border-t border-hairline">
        {receipts.map((r) => (
          <li key={r.user.id} className="flex flex-wrap items-baseline gap-x-3 px-3 py-1.5">
            <span className="min-w-0 flex-1 basis-32 break-words"><bdi>{r.user.name}</bdi></span>
            <span className={`text-xs ${r.read_at ? 'text-ink-secondary' : 'text-ink-muted'}`}>
              {r.read_at ? `read ${formatDateTime(r.read_at)}` : 'not read yet'}
            </span>
            {r.answered_at && (
              <span className="text-xs text-ink-secondary">
                answered {formatDateTime(r.answered_at)}
                {r.answered_agent && <span dir="auto"> by agent {r.answered_agent}</span>}
              </span>
            )}
          </li>
        ))}
      </ul>
    </details>
  )
}

/** Who it went to; opens to every name when the line is shortened. */
function Recipients({ thread }) {
  const line = <span dir="auto" className="break-words">{recipientsLine(thread)}</span>
  if (!thread.to_all && thread.to.length <= 3) return <span>to {line}</span>
  return (
    <details className="min-w-0">
      <summary className="cursor-pointer">to {line}</summary>
      <span dir="auto" className="mt-1 block break-words">{thread.to.map((p) => p.name).join(', ')}</span>
    </details>
  )
}

function TaskLine({ task }) {
  return (
    <p className="rounded-lg bg-surface-raised px-3 py-2 text-sm text-ink-secondary">
      About{' '}
      <Link to={`/board?task=${task.id}`} className="font-medium text-series1 underline-offset-2 hover:underline">
        {task.key}
      </Link>
      {task.title ? (
        <>
          {' '}
          <span dir="auto" className="break-words">{task.title}</span> ({STATUS_LABELS[task.status] ?? task.status})
        </>
      ) : (
        ', a task you cannot open'
      )}
      . Decisions about it stay on the task.
    </p>
  )
}

function EditForm({ thread, text, first, onSaved, onCancel }) {
  const [subject, setSubject] = useState(thread.subject)
  const [body, setBody] = useState(text.body)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState(null)

  async function submit(event) {
    event.preventDefault()
    setBusy(true)
    setError(null)
    try {
      const payload = first ? { subject: subject.trim(), body: body.trim() } : { body: body.trim() }
      onSaved(await api.editMessageText(thread.id, text.id, payload))
    } catch (err) {
      setError(err.message)
      setBusy(false)
    }
  }

  return (
    <form onSubmit={submit} className="mt-2 space-y-3">
      {first && (
        <div>
          <label className="block text-xs font-medium" htmlFor={`edit-subject-${text.id}`}>Subject</label>
          <input
            id={`edit-subject-${text.id}`}
            dir="auto"
            required
            maxLength={MESSAGE_SUBJECT_MAX}
            value={subject}
            onChange={(event) => setSubject(event.target.value)}
            className={inputClass}
          />
        </div>
      )}
      <WithPreview value={body}>
        <textarea
          aria-label="Your text"
          dir="auto"
          rows={5}
          autoFocus
          required
          maxLength={MESSAGE_BODY_MAX}
          value={body}
          onChange={(event) => setBody(event.target.value)}
          className={inputClass}
        />
      </WithPreview>
      {error && <ErrorLine>{error}</ErrorLine>}
      <div className="flex justify-end gap-2">
        <button type="button" className={secondaryButton} onClick={onCancel}>Cancel</button>
        <button type="submit" className={primaryButton} disabled={busy || !body.trim() || (first && !subject.trim())}>
          {busy ? 'Saving…' : 'Save'}
        </button>
      </div>
    </form>
  )
}

function Text({ thread, text, first, onSaved, onHide }) {
  const [editing, setEditing] = useState(false)
  const minutes = Math.ceil(editTimeLeft(text) / 60_000)

  return (
    <li className="px-4 py-3 sm:px-5">
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-sm">
        <Author row={text} className="font-medium" />
        <span className="ms-auto text-xs text-ink-muted">
          <time dateTime={text.created_at} title={formatDateTime(text.created_at)}>{formatRelative(text.created_at)}</time>
          {text.edited_at && <span title={`Edited ${formatDateTime(text.edited_at)}`}> · edited</span>}
        </span>
      </div>
      {text.hidden_at ? (
        <p className="mt-1.5 text-sm italic text-ink-muted">
          <span dir="auto">{text.hidden_by?.name}</span> (admin) hid this text, {formatDateTime(text.hidden_at)}.
        </p>
      ) : editing ? (
        <EditForm
          thread={thread}
          text={text}
          first={first}
          onCancel={() => setEditing(false)}
          onSaved={(saved) => {
            setEditing(false)
            onSaved(saved)
          }}
        />
      ) : (
        <>
          <RichText className="mt-1.5 leading-relaxed [overflow-wrap:anywhere]">{text.body}</RichText>
          {(minutes > 0 || thread.can_hide) && (
            <div className="mt-2 flex flex-wrap gap-4">
              {minutes > 0 && (
                <button type="button" className={linkButton} onClick={() => setEditing(true)}>
                  Edit ({minutes} min left)
                </button>
              )}
              {thread.can_hide && (
                <button type="button" className={linkButton} onClick={() => onHide(text, first)}>
                  Hide
                </button>
              )}
            </div>
          )}
        </>
      )}
    </li>
  )
}

/**
 * One thread: what was sent, who read it (for the sender), the replies and the
 * answer box. Showing it marks it as read. `drafts` keeps an unsent answer
 * while you look at another thread.
 */
export default function ThreadView({ id, drafts, onBack, onChanged }) {
  const [thread, setThread] = useState(null)
  const [error, setError] = useState(null)
  const [missing, setMissing] = useState(false)
  const [reply, setReply] = useState(drafts.get(id) ?? '')
  const [busy, setBusy] = useState(false)
  const headingRef = useRef(null)
  const latest = useRef(0)
  const onChangedRef = useRef(onChanged)
  onChangedRef.current = onChanged

  const load = useCallback(async () => {
    const request = ++latest.current
    try {
      const found = await api.message(id)
      if (request !== latest.current) return
      setThread(found)
      setError(null)
      // Read means on the screen: never while the tab is in the background.
      if (found.unread && document.visibilityState === 'visible') {
        await api.markMessageRead(id, found.texts[found.texts.length - 1].id)
        onChangedRef.current()
      }
    } catch (err) {
      if (request !== latest.current) return
      if (err.status === 404) setMissing(true)
      setError(err.message)
    }
  }, [id])

  useEffect(() => {
    load()
    const refresh = () => document.visibilityState === 'visible' && load()
    const timer = setInterval(refresh, REFRESH_MS)
    document.addEventListener('visibilitychange', refresh)
    return () => {
      clearInterval(timer)
      document.removeEventListener('visibilitychange', refresh)
      latest.current += 1
    }
  }, [load])

  // A new thread on the screen: a screen reader starts at its subject.
  const loaded = Boolean(thread)
  useEffect(() => {
    if (loaded) headingRef.current?.focus({ preventScroll: true })
  }, [loaded])

  function changeReply(value) {
    setReply(value)
    drafts.set(id, value)
  }

  function accept(saved) {
    // An answer still on its way is older than this one.
    latest.current += 1
    setThread(saved)
    onChanged()
  }

  async function run(action) {
    setBusy(true)
    setError(null)
    try {
      await action()
    } catch (err) {
      setError(err.message)
    } finally {
      setBusy(false)
    }
  }

  function send(event) {
    event?.preventDefault()
    if (!reply.trim() || busy) return
    run(async () => {
      accept(await api.replyToMessage(id, reply.trim()))
      changeReply('')
    })
  }

  function hide(text, first) {
    const question = first
      ? 'Hide this message? Its subject and text disappear for everybody and it closes. A line stays with your name and the time.'
      : 'Hide this text? It disappears for everybody. A line stays with your name and the time.'
    if (!window.confirm(question)) return
    run(async () => {
      await api.hideMessageText(id, text.id)
      await load()
      onChanged()
    })
  }

  const back = (
    <button type="button" onClick={onBack} className="text-sm text-series1 mb-3 block underline-offset-2 hover:underline lg:hidden">
      <span aria-hidden="true">‹ </span>All messages
    </button>
  )

  if (!thread) {
    return (
      <div className="space-y-3 p-4 sm:p-5">
        {back}
        {error ? (
          <ErrorLine onRetry={missing ? undefined : load}>
            {missing ? 'That message does not exist, or it was not sent to you.' : error}
          </ErrorLine>
        ) : (
          <p role="status" className="text-sm text-ink-muted">Loading…</p>
        )}
      </div>
    )
  }

  return (
    <article aria-labelledby="thread-subject">
      <header className="border-b border-hairline p-4 sm:p-5">
        {back}
        <div className="space-y-3">
        <div className="flex flex-wrap items-start gap-x-3 gap-y-2">
          <h2
            id="thread-subject"
            ref={headingRef}
            tabIndex={-1}
            dir="auto"
            className="min-w-0 flex-1 basis-60 text-lg font-semibold outline-none [overflow-wrap:anywhere]"
          >
            {thread.subject}
          </h2>
          {thread.can_close && (
            <button
              type="button"
              className={secondaryButton}
              disabled={busy}
              title={thread.closed_at ? undefined : 'Answered, done: nobody has to answer any more'}
              onClick={() => run(async () => accept(await (thread.closed_at ? api.reopenMessage(id) : api.closeMessage(id))))}
            >
              {thread.closed_at ? 'Open again' : 'Close, done'}
            </button>
          )}
        </div>
        <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-ink-secondary">
          <ThreadState thread={thread} showInfo />
          <span className="tabular text-ink-muted">{thread.key}</span>
          <Author row={thread} />
          <Recipients thread={thread} />
        </div>
        {thread.task && <TaskLine task={thread.task} />}
        {thread.receipts && <Receipts thread={thread} />}
        </div>
      </header>

      <ol className="divide-y divide-hairline" aria-label="Texts, oldest first">
        {thread.texts.map((text, index) => (
          <Text key={text.id} thread={thread} text={text} first={index === 0} onSaved={accept} onHide={hide} />
        ))}
      </ol>

      <footer className="border-t border-hairline p-4 sm:p-5">
        {error && <div className="mb-3"><ErrorLine>{error}</ErrorLine></div>}
        {thread.can_reply ? (
          <form onSubmit={send}>
            <label className="mb-1 block text-sm font-medium" htmlFor="message-reply">
              {thread.waiting ? 'Your answer' : 'Reply'}
            </label>
            <WithPreview value={reply}>
              <textarea
                id="message-reply"
                dir="auto"
                rows={4}
                maxLength={MESSAGE_BODY_MAX}
                value={reply}
                onChange={(event) => changeReply(event.target.value)}
                onKeyDown={(event) => {
                  if (event.key === 'Enter' && (event.ctrlKey || event.metaKey)) send(event)
                }}
                className={inputClass}
              />
            </WithPreview>
            <div className="mt-2 flex flex-wrap items-center justify-end gap-3">
              <span className="me-auto text-xs text-ink-secondary">
                {thread.to.length > 1 ? `All ${thread.to.length + 1} people in this message can read it. ` : ''}
                <span className="hidden lg:inline">Ctrl+Enter sends.</span>
              </span>
              <button type="submit" className={primaryButton} disabled={busy || !reply.trim()}>
                {thread.waiting ? 'Send answer' : 'Reply'}
              </button>
            </div>
          </form>
        ) : (
          <p className="text-sm text-ink-secondary">
            {thread.mine ? 'You closed this message.' : 'This message is closed.'} Nobody can reply any more.
          </p>
        )}
      </footer>
    </article>
  )
}
