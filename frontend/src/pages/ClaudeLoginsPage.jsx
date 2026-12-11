import { useCallback, useEffect, useRef, useState } from 'react'
import { api, ApiError } from '../api/client'
import { useAuth } from '../auth/AuthContext'
import ClaudeFleet from '../components/ClaudeFleet'
import { formatDateTime } from '../lib/format'

// While you hold an account the page refreshes every few seconds, so a code
// shows as soon as the relay posts it. Otherwise it refreshes slowly.
const FAST_MS = 4_000
const SLOW_MS = 30_000

// What happened on a past hold, from the server's outcome.
const OUTCOME_TEXT = {
  signed_in: 'signed in',
  opened: 'opened the code, did not confirm',
  code_unopened: 'code came, not opened',
  no_code: 'no login email came',
}

// Browser notifications: asked for on the first click that needs them (a
// hold or "Tell me when free"), so they reach you in another tab.
function askNotify() {
  try {
    if ('Notification' in window && Notification.permission === 'default') Notification.requestPermission()
  } catch {
    /* not supported here: the page still updates */
  }
}

function notify(title, body) {
  try {
    if ('Notification' in window && Notification.permission === 'granted') {
      new Notification(title, { body, tag: title })
    }
  } catch {
    /* some browsers only allow notifications from a service worker */
  }
  if (document.visibilityState !== 'visible') document.title = `● ${title}`
}

const BUTTON =
  'rounded-lg bg-series1 px-3 py-1.5 text-sm font-medium text-white transition hover:opacity-90 disabled:opacity-60'
const QUIET =
  'rounded-lg border border-hairline px-3 py-1.5 text-sm transition hover:bg-surface-raised disabled:opacity-60'

function asDate(value) {
  if (!value) return null
  const d = new Date(/[Zz]|[+-]\d{2}:?\d{2}$/.test(value) ? value : `${value}Z`)
  return Number.isNaN(d.getTime()) ? null : d
}

function fromNow(value, now) {
  const d = asDate(value)
  if (!d) return '—'
  const s = Math.round((d.getTime() - now) / 1000)
  const abs = Math.abs(s)
  const text =
    abs < 60 ? `${abs} s` : abs < 3600 ? `${Math.round(abs / 60)} min` : abs < 86400 * 2 ? `${Math.round(abs / 3600)} h` : `${Math.round(abs / 86400)} days`
  return s >= 0 ? `in ${text}` : `${text} ago`
}

const WEEKDAYS = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat']
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']

// "Sat 29 Nov, 15:00" in the reader's own time zone.
function dayAndTime(d, comma = ',') {
  const time = `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`
  return `${WEEKDAYS[d.getDay()]} ${d.getDate()} ${MONTHS[d.getMonth()]}${comma} ${time}`
}

// "2 Jan": an estimated date, so no time of day.
function dayMonth(value) {
  const d = asDate(value)
  return d ? `${d.getDate()} ${MONTHS[d.getMonth()]}` : '—'
}

// When a limit resets: the local date and time plus how far away it is. Null
// when the hub has no reset time, so the card says nothing it does not know.
function resetLine(value, now) {
  const d = asDate(value)
  if (!d) return null
  if (d.getTime() <= now) return 'Reset; new usage not checked yet'
  return `Resets ${dayAndTime(d)} (${fromNow(value, now)})`
}

// The soonest weekly reset still ahead, among the accounts on the page.
function nextWeeklyReset(accounts, now) {
  let best = null
  for (const account of accounts || []) {
    const d = asDate(account.usage?.weekly_resets_at)
    if (d && d.getTime() > now && (!best || d < best.at)) best = { name: account.name, at: d }
  }
  return best
}

// `big`: the weekly bar, full card width and taller; the others sit below it.
function Meter({ label, pct, resets, now, big = false }) {
  const known = typeof pct === 'number'
  const tone = !known ? 'bg-surface-raised' : pct >= 90 ? 'bg-critical' : pct >= 70 ? 'bg-warning' : 'bg-series1'
  const reset = resetLine(resets, now)
  return (
    <div>
      <div className={`flex justify-between ${big ? 'text-sm font-medium text-ink' : 'text-xs text-ink-secondary'}`}>
        <span>{label}</span>
        <span>{known ? `${pct}%` : 'unknown'}</span>
      </div>
      <div className={`mt-1 overflow-hidden rounded-full bg-surface-raised ${big ? 'h-3' : 'h-1.5'}`}>
        <div className={`h-full ${tone}`} style={{ width: `${known ? Math.min(100, pct) : 0}%` }} />
      </div>
      {reset && <div className="mt-0.5 text-[11px] text-ink-muted">{reset}</div>}
    </div>
  )
}

function CodeRow({ item, now }) {
  const [shown, setShown] = useState(null)
  const [error, setError] = useState('')
  const [copied, setCopied] = useState(false)

  const reveal = async () => {
    setError('')
    try {
      setShown(await api.claudeReveal(item.id))
    } catch (err) {
      setError(err.message)
    }
  }
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(shown.code)
      setCopied(true)
      setTimeout(() => setCopied(false), 1500)
    } catch {
      /* the code is on screen; copying by hand still works */
    }
  }

  const what =
    item.kind === 'login_code'
      ? 'Login code'
      : item.kind === 'login_link'
        ? 'Login link'
        : item.kind === 'gmail_forwarding'
          ? 'Gmail forwarding request'
          : item.kind === 'parser_miss'
            ? 'Claude email the relay could not read'
            : 'Email'
  return (
    <li className={`rounded-lg border border-hairline p-3 ${item.expired ? 'opacity-60' : ''}`}>
      <div className="flex flex-wrap items-center gap-2 text-sm">
        <span className="font-medium">{what}</span>
        <span className="text-ink-muted">received {fromNow(item.received_at, now)}</span>
        {item.replaced && <span className="text-xs text-warning">replaced by a newer email</span>}
        {!item.replaced && item.expired && <span className="text-xs text-warning">probably expired</span>}
      </div>
      {item.subject && <div dir="auto" className="mt-1 text-xs text-ink-muted">{item.subject}</div>}
      <div className="mt-2 flex flex-wrap items-center gap-2">
        {!shown && (item.has_code || item.has_link) && (
          <button type="button" className={BUTTON} onClick={reveal}>
            Show
          </button>
        )}
        {shown?.code && (
          <>
            <code className="rounded-md bg-surface-raised px-3 py-1 text-lg font-semibold tracking-widest">{shown.code}</code>
            <button type="button" className={QUIET} onClick={copy}>
              {copied ? 'Copied' : 'Copy'}
            </button>
          </>
        )}
        {shown?.link && (
          <a href={shown.link} target="_blank" rel="noreferrer noopener" className={QUIET}>
            Open login link (works once)
          </a>
        )}
        {error && <span className="text-sm text-critical">{error}</span>}
      </div>
    </li>
  )
}

function AccountCard({ account, now, holdMinutes, isAdmin, onChange, suggested, watching, onWatch }) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const hold = account.hold

  const act = async (fn) => {
    askNotify()
    setBusy(true)
    setError('')
    try {
      onChange(await fn(account.name))
    } catch (err) {
      setError(err instanceof ApiError && err.detail?.message ? err.detail.message : err.message)
    } finally {
      setBusy(false)
    }
  }

  const ends = asDate(hold.ends_at)
  const left = ends ? Math.max(0, Math.round((ends.getTime() - now) / 1000)) : 0
  const leftText = `${Math.floor(left / 60)}:${String(left % 60).padStart(2, '0')}`

  return (
    <section className="flex flex-col gap-4 rounded-xl border border-hairline bg-surface p-4">
      <header className="flex items-start justify-between gap-3">
        <div>
          <div className="flex flex-wrap items-baseline gap-x-2">
            <h2 className="text-lg font-semibold uppercase tracking-tight">{account.name}</h2>
            {account.email && (
              <span dir="ltr" className="select-all break-all text-sm text-ink-secondary">
                {account.email}
              </span>
            )}
          </div>
          {account.label && <div dir="auto" className="text-sm text-ink-secondary">{account.label}</div>}
        </div>
        <div className="flex flex-wrap items-center justify-end gap-2">
          {suggested && hold.state === 'free' && (
            <span className="rounded-full bg-good px-2 py-0.5 text-xs font-medium text-white">suggested</span>
          )}
          {isAdmin && account.visibility === 'admin' && (
            <span className="rounded-full border border-hairline px-2 py-0.5 text-xs text-ink-muted">only you</span>
          )}
          {hold.state === 'free' && <span className="rounded-full border border-good/40 px-2 py-0.5 text-xs text-good">free</span>}
          {hold.state === 'busy' && <span className="rounded-full border border-warning px-2 py-0.5 text-xs text-warning">in use</span>}
          {hold.state === 'mine' && <span className="rounded-full bg-series1 px-2 py-0.5 text-xs font-medium text-white">yours · {leftText}</span>}
        </div>
      </header>

      <div className={`flex flex-col gap-3 ${account.usage.stale ? 'opacity-50' : ''}`}>
        <Meter big label="Week (all models)" pct={account.usage.weekly_pct} resets={account.usage.weekly_resets_at} now={now} />
        <div className="grid grid-cols-2 gap-3">
          <Meter label="Session (5 h)" pct={account.usage.session_pct} resets={account.usage.session_resets_at} now={now} />
          <Meter label="Fable week" pct={account.usage.fable_pct} resets={account.usage.fable_resets_at} now={now} />
        </div>
      </div>

      <div className="-mt-2 text-[11px] text-ink-muted">
        {account.usage.updated_at ? `Usage checked ${fromNow(account.usage.updated_at, now)}` : 'Usage not checked yet'}
        {account.usage.stale && account.usage.updated_at ? ' (old, may be wrong)' : ''}
        {isAdmin && (
          <> · last relayed email {account.last_relayed_at ? fromNow(account.last_relayed_at, now) : 'never'}</>
        )}
      </div>

      {account.using?.length > 0 && (
        <div className="text-xs text-ink-secondary">
          <div className="mb-1 font-medium text-ink-muted">Using this account</div>
          <ul className="space-y-0.5">
            {account.using.map((u) => (
              <li key={`${u.by}-${u.signed_in_at}`} dir="auto">
                {u.mine ? 'You' : u.by}
                {u.hidden ? ' (hidden from the team)' : ''} · signed in {formatDateTime(u.signed_in_at)} · login ends
                about {dayMonth(u.ends_about)}
              </li>
            ))}
          </ul>
        </div>
      )}

      {isAdmin && account.logins?.length > 0 && (
        <div className="text-xs text-ink-secondary">
          <div className="mb-1 font-medium text-ink-muted">Signed in on (servers)</div>
          <ul className="flex flex-wrap gap-x-4 gap-y-1">
            {account.logins.map((l) => (
              <li key={l.host}>
                {l.host}: {l.ends_at ? `ends ${fromNow(l.ends_at, now)}` : l.level || '—'}
              </li>
            ))}
          </ul>
        </div>
      )}

      {hold.state === 'free' && (
        <div>
          <button type="button" className={BUTTON} disabled={busy} onClick={() => act(api.claudeHold)}>
            Use this account
          </button>
          {account.near_limit && (
            <p className="mt-2 text-xs text-warning">Near its usage limit: pick another account if you can.</p>
          )}
          <p className="mt-2 text-xs text-ink-muted">
            Holds it for you for {holdMinutes} minutes. Then ask Claude for a login email; the code shows here, only to you.
          </p>
        </div>
      )}

      {hold.state === 'busy' && (
        <div className="flex flex-col gap-2">
          <p className="text-sm text-ink-secondary">
            {hold.by ? `${hold.by} is signing in with it.` : 'Busy right now.'} Free {fromNow(hold.ends_at, now)}, or pick
            another account.
          </p>
          <div>
            <button type="button" className={QUIET} onClick={() => onWatch(account.name)}>
              {watching ? 'Watching: you will be told when it is free' : 'Tell me when free'}
            </button>
          </div>
        </div>
      )}

      {hold.state === 'mine' && (
        <div className="flex flex-col gap-3">
          <ol className="list-decimal space-y-1 pl-5 text-sm text-ink-secondary">
            <li>Now (not before) sign in to Claude with this account and choose to get a login email. Already signed in with no email needed? Press “I'm signed in” right away.</li>
            <li>Wait a minute: the code or link shows below.</li>
            <li>When it worked, press “I'm signed in”.</li>
          </ol>
          {account.items.length === 0 ? (
            <div className="rounded-lg border border-dashed border-hairline p-3 text-sm text-ink-muted">
              Waiting for the email… (checks every few seconds)
            </div>
          ) : (
            <ul className="flex flex-col gap-2">
              {account.items.map((item) => (
                <CodeRow key={item.id} item={item} now={now} />
              ))}
            </ul>
          )}
          <div className="flex flex-wrap gap-2">
            <button type="button" className={BUTTON} disabled={busy} onClick={() => act(api.claudeSignedIn)}>
              I'm signed in
            </button>
            <button type="button" className={QUIET} disabled={busy} onClick={() => act(api.claudeHold)}>
              More time
            </button>
            <button type="button" className={QUIET} disabled={busy} onClick={() => act(api.claudeRelease)}>
              Let go
            </button>
          </div>
        </div>
      )}

      {isAdmin && hold.state !== 'mine' && account.items.length > 0 && (
        <details className="text-sm">
          <summary className="cursor-pointer text-ink-secondary">Emails for this account ({account.items.length})</summary>
          <ul className="mt-2 flex flex-col gap-2">
            {account.items.map((item) => (
              <CodeRow key={item.id} item={item} now={now} />
            ))}
          </ul>
        </details>
      )}

      {!isAdmin && hold.state !== 'mine' && account.last_hold && !account.last_hold.signed_in && (
        <div className="flex flex-col gap-3 rounded-lg border border-hairline p-3">
          <div className="text-sm text-ink-secondary">
            Your hold ended. Emails that came for it stay here until {formatDateTime(account.last_hold.visible_until)}, unless
            someone else takes the account.
          </div>
          {account.items.length === 0 ? (
            <div className="text-sm text-ink-muted">
              No email came. If you got in without one (your browser was already signed in), press “I'm signed in” so the
              team knows; otherwise take the account again to retry.
            </div>
          ) : (
            <ul className="flex flex-col gap-2">
              {account.items.map((item) => (
                <CodeRow key={item.id} item={item} now={now} />
              ))}
            </ul>
          )}
          <div>
            <button type="button" className={QUIET} disabled={busy} onClick={() => act(api.claudeSignedIn)}>
              I'm signed in
            </button>
          </div>
        </div>
      )}

      {account.recent.length > 0 && (
        <div className="border-t border-hairline pt-3 text-xs text-ink-secondary">
          <div className="mb-1 font-medium text-ink-muted">Recent holds</div>
          <ul className="space-y-0.5">
            {account.recent.map((r, i) => (
              <li key={i} dir="auto">
                {r.by}
                {r.hidden ? ' (hidden from the team)' : ''} · {formatDateTime(r.started_at)} ·{' '}
                {r.running ? 'holding now' : OUTCOME_TEXT[r.outcome] || r.outcome}
                {r.outcome === 'signed_in' && !r.code_opened ? ' (no code opened here)' : ''}
              </li>
            ))}
          </ul>
        </div>
      )}

      {error && <p className="text-sm text-critical">{error}</p>}
    </section>
  )
}

export default function ClaudeLoginsPage() {
  const { isAdmin } = useAuth()
  const [data, setData] = useState(null)
  const [error, setError] = useState('')
  const [hidden, setHidden] = useState(false)
  const [switching, setSwitching] = useState(false)
  const [now, setNow] = useState(Date.now())
  const latest = useRef(0)

  const load = useCallback(async () => {
    const ticket = ++latest.current
    try {
      const next = await api.claudeAccounts()
      if (ticket === latest.current) {
        setData(next)
        setError('')
        setHidden(false)
      }
    } catch (err) {
      if (ticket !== latest.current) return
      // 404 for a signed-in person: an admin has not shown the page to the team.
      if (err instanceof ApiError && err.status === 404) {
        setData(null)
        setError('')
        setHidden(true)
      } else setError(err.message)
    }
  }, [])

  // Admins show the page to the team, or hide it again; no deploy needed.
  const setTeamVisible = async (visible) => {
    const question = visible
      ? 'Show Claude logins to the team? People with the member or lead role will see the link and the team accounts.'
      : 'Hide Claude logins from the team? Only admins will see the page.'
    if (!window.confirm(question)) return
    setSwitching(true)
    try {
      await api.claudeSetVisibility(visible)
      await load()
    } catch (err) {
      setError(err.message)
    } finally {
      setSwitching(false)
    }
  }

  // Accounts you asked to hear about when they are free (this tab only).
  const [watching, setWatching] = useState(() => new Set())
  const seenItems = useRef(null)
  const warnedHolds = useRef(new Set())

  const holding = !!data?.accounts?.some((a) => a.hold.state === 'mine' || a.last_hold)
  // While you wait for a code or a free account, keep checking in a hidden tab too.
  const keepPolling = holding || watching.size > 0

  useEffect(() => {
    load()
    const id = setInterval(() => {
      if (keepPolling || document.visibilityState === 'visible') load()
    }, keepPolling ? FAST_MS : SLOW_MS)
    const onFocus = () => {
      document.title = 'TaskFlow'
      load()
    }
    window.addEventListener('focus', onFocus)
    return () => {
      clearInterval(id)
      window.removeEventListener('focus', onFocus)
    }
  }, [load, keepPolling])

  useEffect(() => {
    const id = setInterval(() => setNow(Date.now()), 1000)
    return () => clearInterval(id)
  }, [])

  // Tell the person when their code arrives, when the account they watch is
  // free, and a minute before their hold ends.
  useEffect(() => {
    if (!data) return
    const first = seenItems.current === null
    if (first) seenItems.current = new Set()
    for (const account of data.accounts) {
      const mineNow = account.hold.state === 'mine' || (!isAdmin && account.last_hold)
      for (const item of account.items) {
        if (!seenItems.current.has(item.id)) {
          seenItems.current.add(item.id)
          if (!first && mineNow) notify(`${account.name.toUpperCase()}: login email arrived`, 'Open Claude logins and press Show.')
        }
      }
      if (watching.has(account.name) && account.hold.state === 'free') {
        notify(`${account.name.toUpperCase()} is free`, 'Take it on the Claude logins page.')
        setWatching((prev) => {
          const next = new Set(prev)
          next.delete(account.name)
          return next
        })
      }
    }
  }, [data, isAdmin, watching])

  useEffect(() => {
    if (!data) return
    for (const account of data.accounts) {
      const h = account.hold
      if (h.state !== 'mine' || warnedHolds.current.has(h.hold_id)) continue
      const ends = asDate(h.ends_at)
      if (ends && ends.getTime() - now <= 60_000) {
        warnedHolds.current.add(h.hold_id)
        notify(`${account.name.toUpperCase()}: your hold ends in a minute`, 'Press More time if you still need it.')
      }
    }
  }, [data, now])

  const toggleWatch = (name) => {
    askNotify()
    setWatching((prev) => {
      const next = new Set(prev)
      if (next.has(name)) next.delete(name)
      else next.add(name)
      return next
    })
  }

  const replace = (account) => {
    // Drop any refresh that started before this change, so it cannot paint
    // the old state over it; then refresh the other cards (taking one account
    // lets go of another).
    latest.current += 1
    setData((prev) => prev && { ...prev, accounts: prev.accounts.map((a) => (a.name === account.name ? account : a)) })
    load()
  }

  const weekly = nextWeeklyReset(data?.accounts, now)

  return (
    <div className="mx-auto flex max-w-[1400px] flex-col gap-6 px-4 py-6 sm:px-6">
      <div>
        <h1 className="text-xl font-semibold tracking-tight">Claude logins</h1>
        <p className="mt-1 max-w-2xl text-sm text-ink-secondary">
          Shared Claude accounts. Pick a free one and press “Use this account”: nobody else can take it for{' '}
          {data?.hold_minutes ?? 5} minutes, and the login code Claude emails shows only to you. Check the usage bars
          and pick an account with room left.
        </p>
        {weekly && (
          <p className="mt-1 text-sm text-ink-secondary">
            Next weekly reset: <span className="font-medium uppercase">{weekly.name}</span>, {dayAndTime(weekly.at, '')}{' '}
            <span className="text-ink-muted">({fromNow(weekly.at.toISOString(), now)})</span>
          </p>
        )}
      </div>

      {isAdmin && data && data.team_visible === false && (
        <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-warning bg-surface p-3 text-sm">
          <div>
            <strong className="text-warning">Hidden from the team.</strong>{' '}
            <span className="text-ink-secondary">Only admins see this page and its link until you show it.</span>
          </div>
          <button type="button" className={BUTTON} disabled={switching} onClick={() => setTeamVisible(true)}>
            Show to the team
          </button>
        </div>
      )}
      {isAdmin && data?.team_visible === true && (
        <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-hairline bg-surface p-3 text-sm">
          <span className="text-ink-muted">The team sees this page.</span>
          <button type="button" className={QUIET} disabled={switching} onClick={() => setTeamVisible(false)}>
            Hide from the team
          </button>
        </div>
      )}

      {hidden && <p className="text-sm text-ink-muted">This page is not open to the team yet.</p>}
      {error && <p className="text-sm text-critical">{error}</p>}
      {data?.relay?.silent && (
        <div className="rounded-xl border border-critical/40 p-3 text-sm">
          <strong>Login emails are not arriving right now.</strong> The relay last checked in{' '}
          {fromNow(data.relay.seen_at, now)}. Codes will not show here until it is back; tell the admin.
        </div>
      )}
      {isAdmin && data?.alerts?.length > 0 && (
        <details className="rounded-xl border border-hairline bg-surface p-3 text-sm">
          <summary className="cursor-pointer font-medium">
            Relay alerts ({data.alerts.length}) · latest {fromNow(data.alerts[0].at, now)}
          </summary>
          <ul className="mt-2 space-y-1 text-ink-secondary">
            {data.alerts.map((a, i) => (
              <li key={i} dir="auto">
                {formatDateTime(a.at)} · {a.text}
              </li>
            ))}
          </ul>
          <p className="mt-2 text-xs text-ink-muted">
            Relay last checked in {data.relay?.seen_at ? fromNow(data.relay.seen_at, now) : 'never'}.
          </p>
        </details>
      )}
      {!data && !error && !hidden && <p className="text-sm text-ink-muted">Loading…</p>}
      {data && data.accounts.length === 0 && (
        <p className="text-sm text-ink-muted">No shared accounts for you yet.</p>
      )}

      {data && data.accounts.length > 0 && (
        <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
          {data.accounts.map((account) => (
            <AccountCard
              key={account.name}
              account={account}
              now={now}
              holdMinutes={data.hold_minutes}
              isAdmin={isAdmin}
              onChange={replace}
              suggested={data.suggested === account.name}
              watching={watching.has(account.name)}
              onWatch={toggleWatch}
            />
          ))}
        </div>
      )}

      {isAdmin && <ClaudeFleet />}

      {isAdmin && data?.unassigned?.length > 0 && (
        <section className="rounded-xl border border-hairline bg-surface p-4">
          <h2 className="text-sm font-semibold">Other relayed emails (only you)</h2>
          <p className="mt-1 text-xs text-ink-muted">Gmail forwarding requests and emails for no known account.</p>
          <div className="mt-3 flex flex-col gap-2">
            {data.unassigned.map((item) => (
              <div key={item.id}>
                {item.requester && <div className="mb-1 text-xs text-ink-muted">From {item.requester}</div>}
                <CodeRow item={item} now={now} />
              </div>
            ))}
          </div>
        </section>
      )}
    </div>
  )
}
