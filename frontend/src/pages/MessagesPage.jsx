import { useCallback, useEffect, useRef, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { api } from '../api/client'
import { useAuth } from '../auth/AuthContext'
import { linkButton, primaryButton } from '../components/board/detail/ui'
import LoadMore from '../components/LoadMore'
import MessageIcon from '../components/messages/MessageIcon'
import NewMessageModal from '../components/messages/NewMessageModal'
import { ErrorLine } from '../components/messages/parts'
import ThreadList from '../components/messages/ThreadList'
import ThreadView from '../components/messages/ThreadView'
import Modal from '../components/Modal'
import { useNotifications } from '../components/notifications/NotificationsContext'
import { formatDateTime } from '../lib/format'
import { MESSAGE_FILTERS } from '../lib/messages'
import { usePagedList } from '../lib/usePagedList'

const EMPTY = {
  all: ['No messages yet.', 'A message tells people something without making a task.'],
  waiting: ['Nothing waits for your answer.', 'Messages that need one show here until you answer or the sender closes them.'],
  sent: ['You sent no messages yet.', 'Here you see who read what you sent.'],
}

function tabClass(active) {
  return [
    'rounded-lg px-2.5 py-1.5 text-sm font-medium transition',
    active ? 'bg-surface-raised text-ink' : 'text-ink-secondary hover:text-ink',
  ].join(' ')
}

/** Admins: that texts were hidden, by whom and when. Never what they said. */
function HiddenModal({ onClose }) {
  const [rows, setRows] = useState(null)
  const [error, setError] = useState(null)
  useEffect(() => {
    api.hiddenMessages().then(setRows).catch((err) => setError(err.message))
  }, [])
  return (
    <Modal title="Hidden messages" onClose={onClose}>
      <p className="text-sm text-ink-secondary">
        The trace of what admins hid. The words and the people stay private.
      </p>
      {error && <div className="mt-3"><ErrorLine>{error}</ErrorLine></div>}
      {!rows && !error && <p className="mt-3 text-sm text-ink-muted">Loading…</p>}
      {rows?.length === 0 && <p className="mt-3 text-sm text-ink-muted">Nothing was hidden.</p>}
      <ul className="mt-3 divide-y divide-hairline text-sm">
        {rows?.map((row) => (
          <li key={row.text_id} className="py-2">
            A text in M-{row.thread_id}, hidden by <span dir="auto">{row.hidden_by.name}</span>,{' '}
            {formatDateTime(row.hidden_at)}
          </li>
        ))}
      </ul>
    </Modal>
  )
}

export default function MessagesPage() {
  const { user, isAdmin, isReadOnly } = useAuth()
  const { messages: counts, refresh } = useNotifications()
  const [searchParams, setSearchParams] = useSearchParams()
  const openId = Number(searchParams.get('m')) || null
  const show = MESSAGE_FILTERS.some((f) => f.value === searchParams.get('show')) ? searchParams.get('show') : 'all'
  const [search, setSearch] = useState('')
  const [q, setQ] = useState('')
  // Null until the names are here.
  const [people, setPeople] = useState(null)
  const [writing, setWriting] = useState(false)
  const [showHidden, setShowHidden] = useState(false)
  // Unsent answers, by thread, while you look at another one.
  const drafts = useRef(new Map())

  useEffect(() => {
    const timer = setTimeout(() => setQ(search.trim()), 300)
    return () => clearTimeout(timer)
  }, [search])

  useEffect(() => {
    api.directory().then(setPeople).catch(() => setPeople([]))
  }, [])

  const fetchPage = useCallback(
    (pageNumber, pageSize) => api.messagesPage({ show, q: q || undefined }, pageNumber, pageSize),
    [show, q],
  )
  const { items, total, loading, loadingMore, error, hasMore, loadMore, reload } = usePagedList(fetchPage)

  // Something arrived or was read: the numbers changed, so the list did.
  const seenCounts = useRef(counts)
  useEffect(() => {
    if (seenCounts.current !== counts) reload()
    seenCounts.current = counts
  }, [counts, reload])

  function setParam(name, value) {
    const next = new URLSearchParams(searchParams)
    if (value) next.set(name, String(value))
    else next.delete(name)
    setSearchParams(next)
  }

  function changed() {
    reload()
    refresh()
  }

  const [emptyTitle, emptyText] = q ? ['No message matches.', 'Try other words.'] : EMPTY[show]

  return (
    <>
      <div className={`mb-4 flex-wrap items-start justify-between gap-3 ${openId ? 'hidden lg:flex' : 'flex'}`}>
        <div>
          <h1 className="text-xl font-semibold tracking-tight">Messages</h1>
          <p className="mt-0.5 max-w-2xl text-sm text-ink-secondary">
            Tell people something that is not a task. Only you and the people you send it to can read it.
          </p>
        </div>
        {!isReadOnly && (
          <button type="button" className={primaryButton} onClick={() => setWriting(true)}>New message</button>
        )}
      </div>

      <div className="grid items-start gap-4 lg:grid-cols-[23rem_minmax(0,1fr)]">
        <section
          aria-label="Messages"
          className={`min-w-0 overflow-hidden rounded-xl border border-hairline bg-surface lg:sticky lg:top-20 lg:block ${
            openId ? 'hidden' : ''
          }`}
        >
          <div className="space-y-2 border-b border-hairline p-3">
            <div className="flex flex-wrap gap-1" role="group" aria-label="Which messages">
              {MESSAGE_FILTERS.map((f) => (
                <button
                  key={f.value}
                  type="button"
                  aria-pressed={show === f.value}
                  onClick={() => setParam('show', f.value === 'all' ? null : f.value)}
                  className={tabClass(show === f.value)}
                >
                  {f.label}
                  {f.value === 'waiting' && counts.waiting > 0 ? ` (${counts.waiting})` : ''}
                </button>
              ))}
            </div>
            <input
              type="search"
              dir="auto"
              aria-label="Search messages"
              placeholder="Search"
              value={search}
              onChange={(event) => setSearch(event.target.value)}
              className="w-full rounded-lg border border-hairline bg-surface-raised px-3 py-1.5 text-sm outline-none focus:border-series1"
            />
          </div>
          <div className="board-scroll overflow-y-auto lg:max-h-[calc(100vh-15rem)]" data-list>
            {error && <div className="p-3"><ErrorLine onRetry={reload}>{error}</ErrorLine></div>}
            {loading && items.length === 0 ? (
              <p role="status" className="px-4 py-8 text-center text-sm text-ink-muted">Loading messages…</p>
            ) : items.length === 0 && !error ? (
              <div className="px-6 py-10 text-center">
                <p className="text-sm font-medium">{emptyTitle}</p>
                <p className="mt-1 text-sm text-ink-secondary">{emptyText}</p>
              </div>
            ) : (
              <ThreadList threads={items} selectedId={openId} onOpen={(id) => setParam('m', id)} />
            )}
            {hasMore && (
              <div className="pb-3">
                <LoadMore
                  shown={items.length}
                  total={total}
                  hasMore={hasMore}
                  loading={loadingMore}
                  onMore={loadMore}
                  noun="messages"
                  scrollRoot="[data-list]"
                />
              </div>
            )}
          </div>
          {isAdmin && (
            <div className="border-t border-hairline px-3 py-2 text-end">
              <button type="button" className={linkButton} onClick={() => setShowHidden(true)}>Hidden messages</button>
            </div>
          )}
        </section>

        <section
          aria-label="Open message"
          className={`min-w-0 rounded-xl border border-hairline bg-surface ${openId ? '' : 'hidden lg:block'}`}
        >
          {openId ? (
            <ThreadView
              key={openId}
              id={openId}
              drafts={drafts.current}
              onBack={() => setParam('m', null)}
              onChanged={changed}
            />
          ) : (
            <div className="grid place-items-center gap-3 px-6 py-24 text-center text-ink-muted">
              <MessageIcon className="h-8 w-8" />
              <p className="text-sm">Pick a message to read it.</p>
            </div>
          )}
        </section>
      </div>

      {writing && (
        <NewMessageModal
          people={people}
          user={user}
          onClose={() => setWriting(false)}
          onSent={(sent) => {
            setWriting(false)
            setParam('m', sent.id)
            changed()
          }}
        />
      )}
      {showHidden && <HiddenModal onClose={() => setShowHidden(false)} />}
    </>
  )
}
