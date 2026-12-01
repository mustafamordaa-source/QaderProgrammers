import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { api } from '../api/client'
import { useAuth } from '../auth/AuthContext'
import AreaPicker, { loadAreas } from '../components/board/AreaPicker'
import MentionTextarea from '../components/board/detail/MentionTextarea'
import {
  dangerButton,
  inputClass,
  linkButton,
  primaryButton,
  secondaryButton,
  sectionTitle,
  smallInputClass,
} from '../components/board/detail/ui'
import LoadMore from '../components/LoadMore'
import WithPreview, { RichText } from '../components/MarkdownPreview'
import Modal from '../components/Modal'
import { KIND_LABELS, STATUS_LABELS, TASK_KINDS } from '../lib/constants'
import {
  FEEDBACK_SORTS,
  FEEDBACK_STATES,
  FEEDBACK_STATUSES,
  FEEDBACK_STATUS_LABELS,
  FEEDBACK_STATUS_STYLES,
  FEEDBACK_TASK_KIND,
  FEEDBACK_TYPES,
  FEEDBACK_TYPE_LABELS,
  FEEDBACK_TYPE_STYLES,
  feedbackAuthor,
  feedbackKey,
} from '../lib/feedback'
import { formatDateTime, formatRelative } from '../lib/format'
import { usePagedList } from '../lib/usePagedList'

const pill = 'inline-flex shrink-0 items-center rounded-full border px-2 py-0.5 text-[11px] font-medium'
const plural = (n, one, many) => `${n} ${n === 1 ? one : many}`

function chipClass(active) {
  return [
    'rounded-full border px-2.5 py-1 text-xs font-medium transition',
    active ? 'border-series1 bg-series1/10 text-series1' : 'border-hairline text-ink-secondary hover:text-ink',
  ].join(' ')
}

function tabClass(active) {
  return [
    'rounded-lg px-3 py-1.5 text-sm font-medium transition',
    active ? 'bg-surface-raised text-ink' : 'text-ink-secondary hover:text-ink',
  ].join(' ')
}

function TypeBadge({ type }) {
  return (
    <span className={`${pill} ${FEEDBACK_TYPE_STYLES[type] ?? 'border-hairline text-ink-secondary'}`}>
      {FEEDBACK_TYPE_LABELS[type] ?? type}
    </span>
  )
}

function StatusBadge({ status }) {
  return (
    <span className={`${pill} ${FEEDBACK_STATUS_STYLES[status] ?? 'border-hairline text-ink-secondary'}`}>
      {FEEDBACK_STATUS_LABELS[status] ?? status}
    </span>
  )
}

/** The "+1" control: the count, and a press to add or take back your vote. */
function VoteButton({ post, canVote, busy, onToggle }) {
  const label = post.voted ? 'Take back your vote' : 'Vote for this'
  return (
    <button
      type="button"
      disabled={!canVote || busy}
      aria-pressed={post.voted}
      aria-label={`${label} (${plural(post.votes_count, 'vote', 'votes')})`}
      title={canVote ? label : plural(post.votes_count, 'vote', 'votes')}
      onClick={(event) => {
        event.stopPropagation()
        onToggle(post)
      }}
      className={[
        'flex w-12 shrink-0 flex-col items-center rounded-lg border px-1 py-1.5 text-xs transition',
        post.voted ? 'border-series1 bg-series1/10 text-series1' : 'border-hairline text-ink-secondary',
        canVote ? 'hover:border-series1 hover:text-series1' : 'cursor-default',
      ].join(' ')}
    >
      <span aria-hidden="true">▲</span>
      <span className="tabular text-sm font-semibold">{post.votes_count}</span>
    </button>
  )
}

function TaskLink({ task }) {
  if (!task) return null
  return (
    <Link to={`/board?task=${task.id}`} className="text-series1 underline-offset-2 hover:underline">
      {task.key}
      {task.status ? ` · ${STATUS_LABELS[task.status] ?? task.status}` : ''}
    </Link>
  )
}

/** Open posts that look like the one being written. */
function SimilarPosts({ matches, loading, onOpen }) {
  if (!loading && matches.length === 0) return null
  return (
    <div className="mt-3 rounded-lg border border-hairline bg-surface-raised px-3 py-2" aria-live="polite">
      <p className="text-xs font-medium text-ink-secondary">
        Similar open posts: vote or comment there instead of posting it twice
        {loading && <span className="ms-2 font-normal text-ink-muted">checking…</span>}
      </p>
      <ul className="mt-1 space-y-1">
        {matches.map((m) => (
          <li key={m.id} className="flex flex-wrap items-center gap-2 text-xs">
            <span className="tabular rounded-full border border-hairline px-1.5 py-0.5">{m.score}%</span>
            <button type="button" className="tabular text-series1 hover:underline" onClick={() => onOpen(m.id)}>
              {m.key}
            </button>
            <span dir="auto" className="min-w-0 flex-1 truncate">{m.title}</span>
            <span className="text-ink-muted">{plural(m.votes_count, 'vote', 'votes')}</span>
          </li>
        ))}
      </ul>
    </div>
  )
}

function PostForm({ people, user, initial, onClose, onSaved, onOpenPost }) {
  const editing = Boolean(initial)
  const [form, setForm] = useState({
    type: initial?.type ?? 'suggestion',
    title: initial?.title ?? '',
    body: initial?.body ?? '',
    area: initial?.area?.slug ?? '',
    forUser: initial?.for_user?.handle ?? (initial?.for_user ? String(initial.for_user.id) : ''),
  })
  const [similar, setSimilar] = useState([])
  const [checking, setChecking] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState(null)
  const update = (key, value) => setForm((current) => ({ ...current, [key]: value }))
  const persons = useMemo(() => (people ?? []).filter((p) => p.account_type !== 'bot'), [people])

  // Look for similar open posts a moment after the title stops changing.
  const title = form.title.trim()
  useEffect(() => {
    if (title.length < 4) {
      setSimilar([])
      return undefined
    }
    let live = true
    setChecking(true)
    const timer = setTimeout(() => {
      api
        .feedbackSimilar(title, initial?.id)
        .then((rows) => live && setSimilar(rows ?? []))
        .catch(() => live && setSimilar([]))
        .finally(() => live && setChecking(false))
    }, 400)
    return () => {
      live = false
      clearTimeout(timer)
    }
  }, [title, initial?.id])

  async function submit(event) {
    event.preventDefault()
    setBusy(true)
    setError(null)
    const payload = {
      type: form.type,
      title,
      body: form.body.trim() || null,
      area: form.area || (editing ? '' : null),
      for: form.forUser || (editing ? '' : null),
    }
    try {
      const saved = editing ? await api.updateFeedback(initial.id, payload) : await api.createFeedback(payload)
      onSaved(saved)
    } catch (err) {
      setError(err.message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <Modal title={editing ? `Edit ${feedbackKey(initial.id)}` : 'New feedback post'} onClose={onClose} wide>
      <form onSubmit={submit} className="space-y-4">
        <div>
          <span className="block text-sm font-medium">What is it?</span>
          <div className="mt-1.5 flex flex-wrap gap-1.5" role="radiogroup" aria-label="Type">
            {FEEDBACK_TYPES.map((type) => (
              <button
                key={type}
                type="button"
                role="radio"
                aria-checked={form.type === type}
                onClick={() => update('type', type)}
                className={chipClass(form.type === type)}
              >
                {FEEDBACK_TYPE_LABELS[type]}
              </button>
            ))}
          </div>
        </div>
        <div>
          <label className="block text-sm font-medium" htmlFor="feedback-title">Title</label>
          <input
            id="feedback-title"
            dir="auto"
            required
            maxLength={200}
            value={form.title}
            onChange={(event) => update('title', event.target.value)}
            placeholder="One line that says it"
            className={inputClass}
          />
          <SimilarPosts matches={similar} loading={checking} onOpen={onOpenPost} />
        </div>
        <div>
          <label className="block text-sm font-medium" htmlFor="feedback-body">Details</label>
          <WithPreview value={form.body}>
            <MentionTextarea
              id="feedback-body"
              rows={6}
              dir="auto"
              value={form.body}
              onChange={(value) => update('body', value)}
              people={people}
              user={user}
              placeholder="What happens, what you expected, where. Type @ to mention someone."
              className={inputClass}
            />
          </WithPreview>
        </div>
        <div className="grid gap-4 sm:grid-cols-2">
          <div>
            <label className="block text-sm font-medium" htmlFor="feedback-area">Area (optional)</label>
            <AreaPicker id="feedback-area" value={form.area} onChange={(slug) => update('area', slug)} />
          </div>
          <div>
            <label className="block text-sm font-medium" htmlFor="feedback-for">For</label>
            <select
              id="feedback-for"
              value={form.forUser}
              onChange={(event) => update('forUser', event.target.value)}
              className={inputClass}
            >
              <option value="">The admins (default)</option>
              {persons.map((p) => (
                <option key={p.id} value={p.handle ?? String(p.id)}>
                  {p.name}
                </option>
              ))}
            </select>
          </div>
        </div>
        {error && (
          <p role="alert" dir="auto" className="rounded-lg border border-critical/40 px-3 py-2 text-sm text-critical">
            {error}
          </p>
        )}
        <div className="flex justify-end gap-2">
          <button type="button" className={secondaryButton} onClick={onClose}>
            Cancel
          </button>
          <button type="submit" className={primaryButton} disabled={busy || !title}>
            {editing ? 'Save' : 'Post'}
          </button>
        </div>
      </form>
    </Modal>
  )
}

/** A lead's form for "Make a task": the kind's headings, with the post's text below them. */
function MakeTaskForm({ post, onMade, onCancel }) {
  const [templates, setTemplates] = useState([])
  const [kind, setKind] = useState(FEEDBACK_TASK_KIND[post.type] ?? 'task')
  const [title, setTitle] = useState(post.title)
  const [description, setDescription] = useState('')
  const [touched, setTouched] = useState(false)
  const [status, setStatus] = useState('to_do')
  const [reason, setReason] = useState('')
  const [needsReason, setNeedsReason] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState(null)

  useEffect(() => {
    api.templates().then(setTemplates).catch(() => setTemplates([]))
  }, [])

  // Until the lead edits the text, it follows the kind: its headings, then what the author wrote.
  useEffect(() => {
    if (touched) return
    const template = templates.find((t) => t.kind === kind)
    const source = `From feedback ${feedbackKey(post.id)} by ${feedbackAuthor(post)}:\n\n${post.body ?? ''}`.trim()
    setDescription(template?.required?.length ? `${template.skeleton}\n${source}` : source)
  }, [templates, kind, touched, post])

  async function submit(event) {
    event.preventDefault()
    setBusy(true)
    setError(null)
    try {
      onMade(
        await api.feedbackMakeTask(post.id, {
          kind,
          title: title.trim(),
          description,
          status,
          duplicate_reason: reason.trim() || null,
        }),
      )
    } catch (err) {
      // A task that looks like an existing one needs a line on how it differs.
      if (err.status === 409 && err.detail?.similar) setNeedsReason(true)
      setError(err.message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <form onSubmit={submit} className="space-y-3 rounded-lg border border-hairline p-3">
      <p className={sectionTitle}>Make a task</p>
      <div className="grid gap-3 sm:grid-cols-3">
        <div>
          <label className="block text-xs font-medium" htmlFor="make-task-kind">Kind</label>
          <select id="make-task-kind" value={kind} onChange={(e) => setKind(e.target.value)} className={smallInputClass}>
            {TASK_KINDS.map((k) => (
              <option key={k} value={k}>{KIND_LABELS[k]}</option>
            ))}
          </select>
        </div>
        <div>
          <label className="block text-xs font-medium" htmlFor="make-task-status">Goes to</label>
          <select
            id="make-task-status"
            value={status}
            onChange={(e) => setStatus(e.target.value)}
            className={smallInputClass}
          >
            <option value="to_do">To do</option>
            <option value="backlog">Backlog</option>
          </select>
        </div>
      </div>
      <div>
        <label className="block text-xs font-medium" htmlFor="make-task-title">Title</label>
        <input
          id="make-task-title"
          dir="auto"
          required
          maxLength={200}
          value={title}
          onChange={(e) => setTitle(e.target.value)}
          className={smallInputClass}
        />
      </div>
      <div>
        <label className="block text-xs font-medium" htmlFor="make-task-description">Description</label>
        <textarea
          id="make-task-description"
          dir="auto"
          rows={8}
          value={description}
          onChange={(e) => {
            setTouched(true)
            setDescription(e.target.value)
          }}
          className={smallInputClass}
        />
      </div>
      {needsReason && (
        <div>
          <label className="block text-xs font-medium" htmlFor="make-task-reason">How does it differ from that task?</label>
          <input
            id="make-task-reason"
            dir="auto"
            maxLength={500}
            value={reason}
            onChange={(e) => setReason(e.target.value)}
            className={smallInputClass}
          />
        </div>
      )}
      {error && <p role="alert" dir="auto" className="text-sm text-critical">{error}</p>}
      <div className="flex justify-end gap-2">
        <button type="button" className={secondaryButton} onClick={onCancel}>
          Cancel
        </button>
        <button type="submit" className={primaryButton} disabled={busy || !title.trim()}>
          Make the task
        </button>
      </div>
    </form>
  )
}

/** A lead's status menu: the status, its reason, and the post to keep for a duplicate. */
function StatusForm({ post, onSaved, onCancel }) {
  const [status, setStatus] = useState(post.status)
  const [reason, setReason] = useState(post.status_reason ?? '')
  const [duplicateOf, setDuplicateOf] = useState(post.duplicate_of_id ? feedbackKey(post.duplicate_of_id) : '')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState(null)
  const needsTask = status === 'planned' && !post.task

  async function submit(event) {
    event.preventDefault()
    setBusy(true)
    setError(null)
    const payload = { status, reason: reason.trim() || null }
    if (status === 'duplicate') payload.duplicate_of = duplicateOf.trim()
    try {
      onSaved(await api.updateFeedback(post.id, payload))
    } catch (err) {
      setError(err.message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <form onSubmit={submit} className="space-y-3 rounded-lg border border-hairline p-3">
      <p className={sectionTitle}>Status</p>
      <div className="flex flex-wrap gap-1.5" role="radiogroup" aria-label="Status">
        {FEEDBACK_STATUSES.map((s) => (
          <button
            key={s}
            type="button"
            role="radio"
            aria-checked={status === s}
            onClick={() => setStatus(s)}
            className={chipClass(status === s)}
          >
            {FEEDBACK_STATUS_LABELS[s]}
          </button>
        ))}
      </div>
      {status === 'duplicate' && (
        <div>
          <label className="block text-xs font-medium" htmlFor="status-duplicate">Duplicate of (the post to keep)</label>
          <input
            id="status-duplicate"
            required
            placeholder="F-12"
            value={duplicateOf}
            onChange={(e) => setDuplicateOf(e.target.value)}
            className={smallInputClass}
          />
          <p className="mt-1 text-xs text-ink-muted">Its votes move to that post.</p>
        </div>
      )}
      {needsTask ? (
        <p className="text-sm text-ink-secondary">Planned means a task exists. Use “Make a task” instead.</p>
      ) : (
        <div>
          <label className="block text-xs font-medium" htmlFor="status-reason">
            {status === 'declined' ? 'Reason (the author reads it)' : 'Note (optional)'}
          </label>
          <textarea
            id="status-reason"
            dir="auto"
            rows={2}
            required={status === 'declined'}
            value={reason}
            onChange={(e) => setReason(e.target.value)}
            className={smallInputClass}
          />
        </div>
      )}
      {error && <p role="alert" dir="auto" className="text-sm text-critical">{error}</p>}
      <div className="flex justify-end gap-2">
        <button type="button" className={secondaryButton} onClick={onCancel}>
          Cancel
        </button>
        <button type="submit" className={primaryButton} disabled={busy || needsTask || status === post.status}>
          Save status
        </button>
      </div>
    </form>
  )
}

function PostDetail({ id, people, user, canWrite, canVote, onClose, onChanged, onOpenPost }) {
  const [post, setPost] = useState(null)
  const [error, setError] = useState(null)
  const [missing, setMissing] = useState(false)
  const [reply, setReply] = useState('')
  const [panel, setPanel] = useState(null) // 'status' | 'task' | 'edit'
  const [busy, setBusy] = useState(false)

  const load = useCallback(async () => {
    try {
      setPost(await api.feedbackPost(id))
      setError(null)
    } catch (err) {
      if (err.status === 404) setMissing(true)
      setError(err.message)
    }
  }, [id])

  useEffect(() => {
    load()
  }, [load])

  function accept(saved) {
    setPost((current) => ({ ...current, ...saved }))
    setPanel(null)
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

  const toggleVote = (row) =>
    run(async () => {
      const saved = row.voted ? await api.feedbackUnvote(row.id) : await api.feedbackVote(row.id)
      setPost((current) => ({ ...current, ...saved }))
      load()
      onChanged()
    })

  const sendReply = (event) => {
    event.preventDefault()
    return run(async () => {
      await api.feedbackComment(id, reply.trim())
      setReply('')
      await load()
      onChanged()
    })
  }

  const closeOwn = (status) => {
    const question =
      status === 'done' ? 'Mark your post as done?' : 'Withdraw your post? It moves to Declined, marked as withdrawn.'
    if (!window.confirm(question)) return
    run(async () => accept(await api.updateFeedback(id, { status })))
  }

  if (panel === 'edit' && post) {
    return (
      <PostForm
        people={people}
        user={user}
        initial={post}
        onClose={() => setPanel(null)}
        onSaved={accept}
        onOpenPost={onOpenPost}
      />
    )
  }

  return (
    <Modal title={post ? `${feedbackKey(post.id)} · ${FEEDBACK_TYPE_LABELS[post.type] ?? post.type}` : 'Feedback'} onClose={onClose} wide>
      {!post ? (
        <p className={`text-sm ${error ? 'text-critical' : 'text-ink-muted'}`} dir="auto">
          {missing ? 'That post does not exist, or you cannot see it.' : (error ?? 'Loading…')}
        </p>
      ) : (
        <div className="space-y-4">
          <div className="flex items-start gap-3">
            <VoteButton post={post} canVote={canVote} busy={busy} onToggle={toggleVote} />
            <div className="min-w-0 flex-1">
              <h3 dir="auto" className="break-words text-base font-semibold">{post.title}</h3>
              <p className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-ink-muted">
                <StatusBadge status={post.status} />
                <span dir="auto">by {feedbackAuthor(post)}</span>
                <time dateTime={post.created_at} title={formatDateTime(post.created_at)}>
                  {formatRelative(post.created_at)}
                </time>
                <span dir="auto">for {post.for_user ? post.for_user.name : 'the admins'}</span>
                {post.area && <span dir="auto">in {post.area.name}</span>}
                {post.task && (
                  <span>
                    task <TaskLink task={post.task} />
                  </span>
                )}
              </p>
            </div>
          </div>

          {post.status === 'duplicate' && post.duplicate_of_id && (
            <p className="rounded-lg border border-hairline px-3 py-2 text-sm text-ink-secondary">
              Duplicate of{' '}
              <button type="button" className="text-series1 hover:underline" onClick={() => onOpenPost(post.duplicate_of_id)}>
                {feedbackKey(post.duplicate_of_id)}
              </button>
              . Its votes moved there.
            </p>
          )}
          {post.status_reason && (
            <div className="rounded-lg border border-hairline px-3 py-2 text-sm">
              <span className="font-medium">{FEEDBACK_STATUS_LABELS[post.status] ?? post.status}:</span>{' '}
              <span dir="auto" className="text-ink-secondary">{post.status_reason}</span>
            </div>
          )}
          {post.duplicates?.length > 0 && (
            <p className="text-xs text-ink-muted">
              Also asked in{' '}
              {post.duplicates.map((dupId, i) => (
                <span key={dupId}>
                  {i > 0 && ', '}
                  <button type="button" className="text-series1 hover:underline" onClick={() => onOpenPost(dupId)}>
                    {feedbackKey(dupId)}
                  </button>
                </span>
              ))}
            </p>
          )}

          {post.body ? (
            <RichText>{post.body}</RichText>
          ) : (
            <p className="text-sm text-ink-muted">No details.</p>
          )}

          {post.voters?.length > 0 && (
            <p dir="auto" className="text-xs text-ink-muted">
              Voted: {post.voters.map((v) => v.name).join(', ')}
            </p>
          )}

          {(post.can_edit || post.can_close_own || post.can_set_status) && !panel && (
            <div className="flex flex-wrap gap-2 border-t border-hairline pt-3">
              {post.can_set_status && (
                <button type="button" className={secondaryButton} onClick={() => setPanel('status')}>
                  Set status
                </button>
              )}
              {post.can_set_status && !post.task && post.status !== 'duplicate' && (
                <button type="button" className={primaryButton} onClick={() => setPanel('task')}>
                  Make a task
                </button>
              )}
              {post.can_edit && (
                <button type="button" className={secondaryButton} onClick={() => setPanel('edit')}>
                  Edit
                </button>
              )}
              {post.can_close_own && !post.can_set_status && (
                <>
                  <button type="button" className={secondaryButton} disabled={busy} onClick={() => closeOwn('done')}>
                    Mark done
                  </button>
                  <button type="button" className={dangerButton} disabled={busy} onClick={() => closeOwn('declined')}>
                    Withdraw
                  </button>
                </>
              )}
            </div>
          )}
          {panel === 'status' && <StatusForm post={post} onSaved={accept} onCancel={() => setPanel(null)} />}
          {panel === 'task' && <MakeTaskForm post={post} onMade={accept} onCancel={() => setPanel(null)} />}

          <section>
            <h4 className={sectionTitle}>{plural(post.comments?.length ?? 0, 'reply', 'replies')}</h4>
            <ul className="mt-2 space-y-3">
              {(post.comments ?? []).map((c) => (
                <li key={c.id} className="rounded-lg border border-hairline px-3 py-2">
                  <p className="flex flex-wrap items-center gap-x-2 text-xs text-ink-muted">
                    <span dir="auto" className="font-medium text-ink-secondary">{feedbackAuthor(c)}</span>
                    <time dateTime={c.created_at} title={formatDateTime(c.created_at)}>
                      {formatRelative(c.created_at)}
                    </time>
                  </p>
                  <div className="mt-1">
                    <RichText>{c.body}</RichText>
                  </div>
                </li>
              ))}
            </ul>
            {canWrite && (
              <form onSubmit={sendReply} className="mt-3">
                <label className="sr-only" htmlFor="feedback-reply">Reply</label>
                <WithPreview value={reply}>
                  <MentionTextarea
                    id="feedback-reply"
                    rows={3}
                    dir="auto"
                    value={reply}
                    onChange={setReply}
                    people={people}
                    user={user}
                    placeholder="Reply. Type @ to mention someone."
                    className={inputClass}
                  />
                </WithPreview>
                <div className="mt-2 flex justify-end">
                  <button type="submit" className={primaryButton} disabled={busy || !reply.trim()}>
                    Reply
                  </button>
                </div>
              </form>
            )}
          </section>
          {error && <p role="alert" dir="auto" className="text-sm text-critical">{error}</p>}
        </div>
      )}
    </Modal>
  )
}

function PostCard({ post, canVote, onOpen, onToggleVote }) {
  return (
    <li className="flex items-start gap-3 px-4 py-3 transition hover:bg-surface-raised">
      <VoteButton post={post} canVote={canVote} onToggle={onToggleVote} />
      <button type="button" onClick={() => onOpen(post.id)} className="min-w-0 flex-1 text-start">
        <span className="flex flex-wrap items-center gap-1.5">
          <TypeBadge type={post.type} />
          <span className="tabular text-xs text-ink-muted">{post.key}</span>
          <StatusBadge status={post.status} />
        </span>
        <span dir="auto" className="mt-1 block break-words text-sm font-medium">{post.title}</span>
        <span className="mt-1 flex flex-wrap gap-x-2 text-xs text-ink-muted">
          <span dir="auto">{feedbackAuthor(post)}</span>
          <span>{formatRelative(post.created_at)}</span>
          <span>{plural(post.comments_count, 'reply', 'replies')}</span>
          {post.for_user && <span dir="auto">for {post.for_user.name}</span>}
          {post.area && <span dir="auto">{post.area.name}</span>}
          {post.task && <span>task {post.task.key}</span>}
        </span>
      </button>
    </li>
  )
}

export default function FeedbackPage() {
  const { user, isAdmin, isReadOnly } = useAuth()
  const canWrite = !isReadOnly
  const [searchParams, setSearchParams] = useSearchParams()
  const openId = Number(searchParams.get('f')) || null
  const [state, setState] = useState('open')
  const [types, setTypes] = useState([])
  const [area, setArea] = useState('')
  const [forMe, setForMe] = useState(false)
  const [mine, setMine] = useState(false)
  const [sort, setSort] = useState('votes')
  const [search, setSearch] = useState('')
  const [q, setQ] = useState('')
  const [areas, setAreas] = useState([])
  const [people, setPeople] = useState([])
  const [creating, setCreating] = useState(false)
  const [teamVisible, setTeamVisible] = useState(null)
  const [switching, setSwitching] = useState(false)
  const [notice, setNotice] = useState(null)

  useEffect(() => {
    const timer = setTimeout(() => setQ(search.trim()), 300)
    return () => clearTimeout(timer)
  }, [search])

  useEffect(() => {
    loadAreas().then(setAreas).catch(() => setAreas([]))
    api.directory().then(setPeople).catch(() => setPeople([]))
    api.feedbackVisibility().then((r) => setTeamVisible(!!r?.visible)).catch(() => setTeamVisible(null))
  }, [])

  const typeKey = types.join(',')
  const fetchPage = useCallback(
    (pageNumber, pageSize) =>
      api.feedbackPage(
        {
          state,
          type: typeKey || undefined,
          area: area || undefined,
          for_me: forMe ? 'true' : undefined,
          mine: mine ? 'true' : undefined,
          q: q || undefined,
          sort,
        },
        pageNumber,
        pageSize,
      ),
    [state, typeKey, area, forMe, mine, q, sort],
  )
  const { items, setItems, total, loading, loadingMore, error, setError, hasMore, loadMore, reload } =
    usePagedList(fetchPage)
  // 404 from the list means the board is hidden from this person.
  const hidden = !isAdmin && teamVisible === false

  const reloadRef = useRef(reload)
  reloadRef.current = reload

  function openPost(id) {
    const next = new URLSearchParams(searchParams)
    if (id) next.set('f', String(id))
    else next.delete('f')
    setSearchParams(next, { replace: !id })
  }

  async function toggleVote(post) {
    setError(null)
    try {
      const saved = post.voted ? await api.feedbackUnvote(post.id) : await api.feedbackVote(post.id)
      setItems((current) => current.map((row) => (row.id === saved.id ? saved : row)))
    } catch (err) {
      setError(err.message)
    }
  }

  // Admins show the board to the team, or hide it again; no deploy needed.
  async function changeVisibility(visible) {
    const question = visible
      ? 'Show Feedback to the team? Everyone with an account will see the link, read every post and (except viewers) post, vote and reply.'
      : 'Hide Feedback from the team? Only admins will see the page. Posts stay.'
    if (!window.confirm(question)) return
    setSwitching(true)
    try {
      const result = await api.feedbackSetVisibility(visible)
      setTeamVisible(!!result?.visible)
    } catch (err) {
      setError(err.message)
    } finally {
      setSwitching(false)
    }
  }

  function toggleType(type) {
    setTypes((current) => (current.includes(type) ? current.filter((t) => t !== type) : [...current, type]))
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold tracking-tight">Feedback</h1>
          <p className="mt-1 max-w-2xl text-sm text-ink-secondary">
            Suggestions, bugs, requests and questions about the platform, this hub or the way we work. Everyone reads
            every post and its answer. Vote for what you need too; a lead turns the ones we will do into tasks.
          </p>
        </div>
        {canWrite && !hidden && (
          <button type="button" className={primaryButton} onClick={() => setCreating(true)}>
            New post
          </button>
        )}
      </div>

      {isAdmin && teamVisible === false && (
        <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-warning bg-surface p-3 text-sm">
          <div>
            <strong className="text-warning">Hidden from the team.</strong>{' '}
            <span className="text-ink-secondary">Only admins see this page and its link until you show it.</span>
          </div>
          <button type="button" className={primaryButton} disabled={switching} onClick={() => changeVisibility(true)}>
            Show to the team
          </button>
        </div>
      )}
      {isAdmin && teamVisible === true && (
        <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-hairline bg-surface p-3 text-sm">
          <span className="text-ink-muted">The team sees this page.</span>
          <button type="button" className={linkButton} disabled={switching} onClick={() => changeVisibility(false)}>
            Hide from the team
          </button>
        </div>
      )}

      {hidden ? (
        <p className="text-sm text-ink-muted">This page is not open to the team yet.</p>
      ) : (
        <>
          <div className="flex flex-wrap items-center gap-2">
            <div role="tablist" aria-label="Which posts" className="flex gap-1">
              {FEEDBACK_STATES.map((s) => (
                <button
                  key={s.value}
                  type="button"
                  role="tab"
                  aria-selected={state === s.value}
                  onClick={() => setState(s.value)}
                  className={tabClass(state === s.value)}
                >
                  {s.label}
                </button>
              ))}
            </div>
            <label className="ms-auto flex items-center gap-2 text-sm text-ink-secondary">
              Sort
              <select
                value={sort}
                onChange={(event) => setSort(event.target.value)}
                className="rounded-lg border border-hairline bg-surface-raised px-2 py-1.5 text-sm"
              >
                {FEEDBACK_SORTS.map((s) => (
                  <option key={s.value} value={s.value}>{s.label}</option>
                ))}
              </select>
            </label>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            {FEEDBACK_TYPES.map((type) => (
              <button
                key={type}
                type="button"
                aria-pressed={types.includes(type)}
                onClick={() => toggleType(type)}
                className={chipClass(types.includes(type))}
              >
                {FEEDBACK_TYPE_LABELS[type]}
              </button>
            ))}
            <button type="button" aria-pressed={forMe} onClick={() => setForMe((on) => !on)} className={chipClass(forMe)}>
              For me
            </button>
            <button type="button" aria-pressed={mine} onClick={() => setMine((on) => !on)} className={chipClass(mine)}>
              Mine
            </button>
            <select
              aria-label="Area"
              value={area}
              onChange={(event) => setArea(event.target.value)}
              className="rounded-lg border border-hairline bg-surface-raised px-2 py-1 text-xs"
            >
              <option value="">Any area</option>
              {areas.map((a) => (
                <option key={a.slug} value={a.slug}>
                  {a.path?.length ? a.path.join(' › ') : a.name}
                </option>
              ))}
            </select>
            <input
              type="search"
              dir="auto"
              aria-label="Search posts"
              placeholder="Search"
              value={search}
              onChange={(event) => setSearch(event.target.value)}
              className="min-w-[10rem] flex-1 rounded-lg border border-hairline bg-surface-raised px-3 py-1.5 text-sm outline-none focus:border-series1"
            />
          </div>

          {notice && (
            <p role="status" dir="auto" className="rounded-lg border border-hairline px-3 py-2 text-sm text-ink-secondary">
              {notice}
            </p>
          )}
          {error && (
            <p role="alert" dir="auto" className="rounded-lg border border-critical/40 px-3 py-2 text-sm text-critical">
              {error}
            </p>
          )}

          {loading ? (
            <p className="text-sm text-ink-muted">Loading posts…</p>
          ) : items.length === 0 ? (
            <div className="rounded-xl border border-dashed border-hairline px-6 py-12 text-center">
              <p className="text-sm font-medium">No posts here.</p>
              <p className="mt-1 text-sm text-ink-muted">
                {canWrite ? 'Change the filters, or write the first one with “New post”.' : 'Change the filters to see more.'}
              </p>
            </div>
          ) : (
            <>
              <ul className="divide-y divide-hairline overflow-hidden rounded-xl border border-hairline bg-surface">
                {items.map((post) => (
                  <PostCard key={post.id} post={post} canVote={canWrite} onOpen={openPost} onToggleVote={toggleVote} />
                ))}
              </ul>
              <LoadMore
                shown={items.length}
                total={total}
                hasMore={hasMore}
                loading={loadingMore}
                onMore={loadMore}
                noun="posts"
              />
            </>
          )}
        </>
      )}

      {creating && (
        <PostForm
          people={people}
          user={user}
          onClose={() => setCreating(false)}
          onOpenPost={(id) => {
            setCreating(false)
            openPost(id)
          }}
          onSaved={(saved) => {
            setCreating(false)
            setNotice(`Posted as ${saved.key}. ${saved.for_user ? saved.for_user.name : 'The admins'} and the leads were told.`)
            reload()
          }}
        />
      )}
      {openId && !creating && (
        <PostDetail
          key={openId}
          id={openId}
          people={people}
          user={user}
          canWrite={canWrite}
          canVote={canWrite}
          onClose={() => openPost(null)}
          onChanged={() => reloadRef.current()}
          onOpenPost={openPost}
        />
      )}
    </div>
  )
}
