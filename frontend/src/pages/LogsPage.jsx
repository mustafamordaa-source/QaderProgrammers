import { useCallback, useEffect, useRef, useState } from 'react'
import { api } from '../api/client'
import { safeHttpsUrl } from '../lib/constants'

/** Qader production and staging logs from Loki (GET /logs). The hub masks
 *  personal data and secrets for everyone but admins. */

const controlClass =
  'rounded-lg border border-hairline bg-surface-raised px-3 py-1.5 text-sm outline-none focus:border-series1'

const ENVS = [
  { value: 'prod', label: 'Production' },
  { value: 'staging', label: 'Staging' },
]
const LEVELS = [
  { value: 'all', label: 'All' },
  { value: 'info', label: 'Info +' },
  { value: 'warning', label: 'Warning +' },
  { value: 'error', label: 'Error +' },
]
const RANGES = [
  { value: '15m', label: 'Last 15 minutes' },
  { value: '1h', label: 'Last hour' },
  { value: '6h', label: 'Last 6 hours' },
  { value: '24h', label: 'Last 24 hours' },
]
const PAGE = 200

const LEVEL_STYLES = {
  CRITICAL: 'border-critical/60 bg-critical/10 text-critical',
  ERROR: 'border-critical/40 text-critical',
  WARNING: 'border-warning/50 text-warning',
  INFO: 'border-series1/40 text-series1',
  DEBUG: 'border-hairline text-ink-muted',
}

const riyadh = new Intl.DateTimeFormat('en-GB', {
  timeZone: 'Asia/Riyadh',
  month: 'short',
  day: '2-digit',
  hour: '2-digit',
  minute: '2-digit',
  second: '2-digit',
  hour12: false,
})

function riyadhTime(iso) {
  const date = new Date(iso)
  return Number.isNaN(date.getTime()) ? iso : riyadh.format(date)
}

function useDebounced(value, delay = 400) {
  const [debounced, setDebounced] = useState(value)
  useEffect(() => {
    const timer = setTimeout(() => setDebounced(value), delay)
    return () => clearTimeout(timer)
  }, [value, delay])
  return debounced
}

function chipClass(active) {
  return [
    'rounded-full border px-3 py-1 text-xs font-medium transition',
    active ? 'border-series1 bg-series1/10 text-series1' : 'border-hairline text-ink-secondary hover:text-ink',
  ].join(' ')
}

function CopyButton({ text }) {
  const [copied, setCopied] = useState(false)
  async function copy() {
    try {
      await navigator.clipboard.writeText(text)
      setCopied(true)
      setTimeout(() => setCopied(false), 1500)
    } catch {
      setCopied(false)
    }
  }
  return (
    <button
      type="button"
      onClick={copy}
      className="shrink-0 rounded-md px-1.5 py-0.5 text-[11px] text-ink-muted transition hover:bg-surface-raised hover:text-ink"
    >
      {copied ? 'Copied' : 'Copy'}
    </button>
  )
}

function lineText(line) {
  return `${line.time} ${line.level} ${line.service} ${line.message}`
}

export default function LogsPage() {
  const [env, setEnv] = useState('prod')
  const [service, setService] = useState('')
  const [level, setLevel] = useState('all')
  const [since, setSince] = useState('1h')
  const [search, setSearch] = useState('')
  const q = useDebounced(search.trim())

  const [services, setServices] = useState([])
  const [configured, setConfigured] = useState(true)
  const [notice, setNotice] = useState(null)

  const [lines, setLines] = useState([])
  const [meta, setMeta] = useState(null)
  const [loading, setLoading] = useState(false)
  const [loadingMore, setLoadingMore] = useState(false)
  const [error, setError] = useState(null)
  const requestId = useRef(0)

  useEffect(() => {
    api
      .logServices()
      .then((body) => {
        setConfigured(body.configured !== false)
        setServices(body.services ?? [])
        setNotice(body.configured === false ? body.detail : body.warning ?? null)
      })
      .catch((err) => setError(err.message))
  }, [])

  const params = useCallback(
    (before) => ({ env, service, level, since, q, limit: PAGE, before }),
    [env, service, level, since, q],
  )

  const run = useCallback(async () => {
    const id = ++requestId.current
    setLoading(true)
    setError(null)
    try {
      const body = await api.logs(params())
      if (id !== requestId.current) return
      setLines(body.lines)
      setMeta(body)
    } catch (err) {
      if (id !== requestId.current) return
      if (err.status === 503) setConfigured(false)
      setError(err.message)
      setLines([])
      setMeta(null)
    } finally {
      if (id === requestId.current) setLoading(false)
    }
  }, [params])

  useEffect(() => {
    if (configured) run()
  }, [run, configured])

  async function loadMore() {
    if (!meta?.next_before) return
    const id = requestId.current
    setLoadingMore(true)
    try {
      const body = await api.logs(params(meta.next_before))
      if (id !== requestId.current) return
      setLines((current) => [...current, ...body.lines])
      setMeta(body)
    } catch (err) {
      setError(err.message)
    } finally {
      setLoadingMore(false)
    }
  }

  const grafana = meta?.grafana_url ? safeHttpsUrl(meta.grafana_url) : null

  return (
    <>
      <div className="mb-4 flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold tracking-tight">Logs</h1>
          <p className="mt-0.5 text-sm text-ink-secondary">
            Qader production and staging logs, newest first. Times are Riyadh time; hover for UTC.
            {meta?.masked && ' Emails, phone numbers, tokens and addresses are masked.'}
          </p>
        </div>
        {grafana && (
          <a
            href={grafana}
            target="_blank"
            rel="noopener noreferrer"
            className="text-sm text-series1 underline-offset-2 hover:underline"
          >
            Open in Grafana
          </a>
        )}
      </div>

      {!configured ? (
        <div className="rounded-xl border border-dashed border-hairline px-6 py-12 text-center">
          <p className="text-sm font-medium">Logs are not configured on this hub yet.</p>
          <p className="mt-1 text-sm text-ink-muted">
            {notice ?? 'An admin sets the LOGS_* settings on the server.'}
          </p>
        </div>
      ) : (
        <>
          <div className="mb-3 flex flex-wrap items-center gap-2" role="search">
            <div className="flex overflow-hidden rounded-lg border border-hairline" role="group" aria-label="Environment">
              {ENVS.map((item) => (
                <button
                  key={item.value}
                  type="button"
                  aria-pressed={env === item.value}
                  onClick={() => setEnv(item.value)}
                  className={`px-3 py-1.5 text-sm transition ${
                    env === item.value ? 'bg-surface-raised font-medium text-ink' : 'text-ink-secondary hover:text-ink'
                  }`}
                >
                  {item.label}
                </button>
              ))}
            </div>
            <select
              aria-label="Service"
              value={service}
              onChange={(e) => setService(e.target.value)}
              className={controlClass}
            >
              <option value="">All services</option>
              {services.map((name) => (
                <option key={name} value={name}>{name}</option>
              ))}
            </select>
            <select aria-label="Time range" value={since} onChange={(e) => setSince(e.target.value)} className={controlClass}>
              {RANGES.map((item) => (
                <option key={item.value} value={item.value}>{item.label}</option>
              ))}
            </select>
            <input
              type="search"
              aria-label="Lines that contain"
              placeholder="Contains text…"
              dir="auto"
              maxLength={200}
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              className={`${controlClass} w-64`}
            />
            <button
              type="button"
              onClick={run}
              disabled={loading}
              className="rounded-lg border border-hairline px-3 py-1.5 text-sm text-ink-secondary transition hover:text-ink disabled:opacity-60"
            >
              {loading ? 'Loading…' : 'Refresh'}
            </button>
          </div>
          <div className="mb-4 flex flex-wrap items-center gap-1.5" role="group" aria-label="Level">
            {LEVELS.map((item) => (
              <button
                key={item.value}
                type="button"
                aria-pressed={level === item.value}
                onClick={() => setLevel(item.value)}
                className={chipClass(level === item.value)}
              >
                {item.label}
              </button>
            ))}
          </div>

          {notice && <p className="mb-3 text-xs text-ink-muted">{notice}</p>}
          {error && (
            <p role="alert" dir="auto" className="mb-4 rounded-lg border border-critical/40 px-3 py-2 text-sm text-critical">
              {error}
            </p>
          )}

          {loading && lines.length === 0 ? (
            <p className="text-sm text-ink-muted">Loading logs…</p>
          ) : lines.length === 0 ? (
            !error && (
              <div className="rounded-xl border border-dashed border-hairline px-6 py-12 text-center">
                <p className="text-sm font-medium">No lines match.</p>
                <p className="mt-1 text-sm text-ink-muted">Try a longer time range, another level or less text.</p>
              </div>
            )
          ) : (
            <ul
              className={`divide-y divide-hairline overflow-hidden rounded-xl border border-hairline bg-surface ${
                loading ? 'opacity-60' : ''
              }`}
            >
              {lines.map((line, index) => (
                <li key={`${line.ts}-${index}`} className="px-3 py-2">
                  <div className="flex flex-wrap items-center gap-2 text-xs">
                    <time dateTime={line.time} title={`${line.time} UTC`} className="tabular text-ink-muted">
                      {riyadhTime(line.time)}
                    </time>
                    <span
                      className={`rounded-full border px-1.5 py-px text-[10px] font-semibold ${
                        LEVEL_STYLES[line.level] ?? 'border-hairline text-ink-muted'
                      }`}
                    >
                      {line.level}
                    </span>
                    <span className="font-medium text-ink-secondary" title={line.container}>{line.service}</span>
                    {line.logger && <span className="truncate text-ink-muted">{line.logger}</span>}
                    <span className="ms-auto" />
                    <CopyButton text={lineText(line)} />
                  </div>
                  <pre
                    dir="auto"
                    className="mt-1 whitespace-pre-wrap break-words font-mono text-xs leading-relaxed text-ink"
                  >
                    {line.message}
                  </pre>
                </li>
              ))}
            </ul>
          )}

          {lines.length > 0 && (
            <div className="mt-3 flex flex-wrap items-center justify-center gap-2 text-xs text-ink-muted">
              <span className="tabular">{lines.length} lines</span>
              {meta?.next_before ? (
                <button
                  type="button"
                  onClick={loadMore}
                  disabled={loadingMore}
                  className="rounded-md px-2 py-1 font-medium text-series1 transition hover:bg-surface disabled:opacity-60"
                >
                  {loadingMore ? 'Loading…' : 'Load older lines'}
                </button>
              ) : (
                <span>That is everything in this range.</span>
              )}
            </div>
          )}
        </>
      )}
    </>
  )
}
