import { useCallback, useEffect, useState } from 'react'
import { api } from '../api/client'
import { formatDateTime, formatRelative } from '../lib/format'
import { groupSeats, isParked, stateTone } from '../lib/fleet'

const REFRESH_MS = 60_000

const TONES = {
  good: 'border-good/40 text-good',
  critical: 'border-critical/50 text-critical',
  warning: 'border-warning/50 text-warning',
  muted: 'border-hairline text-ink-secondary',
}

function Chip({ tone = 'muted', children, title }) {
  return (
    <span title={title} className={`inline-flex items-center rounded-full border px-2 py-0.5 text-[11px] font-medium ${TONES[tone]}`}>
      {children}
    </span>
  )
}

// One seat. How to reach it unfolds inside the row on hover or keyboard focus.
function SeatRow({ seat }) {
  const reach = Object.entries(seat.reach || {})
  return (
    <tr tabIndex={reach.length ? 0 : undefined} className="group border-t border-hairline align-top focus:outline-none focus-visible:bg-surface-raised">
      <td className="py-1.5 pe-3 font-medium" dir="auto">
        {seat.name}
        {reach.length > 0 && (
          <div className="hidden max-w-md pt-1 text-[11px] font-normal text-ink-muted group-hover:block group-focus:block">
            {reach.map(([key, value]) => (
              <div key={key} dir="auto">
                <span className="text-ink-secondary">{key}:</span> {value}
              </div>
            ))}
          </div>
        )}
      </td>
      <td className="py-1.5 pe-3">
        <Chip tone={stateTone(seat.state)}>{seat.state}</Chip>
      </td>
      <td className="py-1.5 pe-3 uppercase">{seat.account || '—'}</td>
      <td className={`py-1.5 pe-3 ${isParked(seat.mode) ? 'text-warning' : ''}`}>{seat.mode || '—'}</td>
      <td className="max-w-xs truncate py-1.5 pe-3 text-ink-secondary" dir="auto" title={seat.task || ''}>
        {seat.task || '—'}
      </td>
      <td className="whitespace-nowrap py-1.5 pe-3 text-ink-secondary" title={seat.progress_at ? formatDateTime(seat.progress_at) : ''}>
        {seat.progress_at ? formatRelative(seat.progress_at) : '—'}
      </td>
      <td className="max-w-[14rem] truncate py-1.5 text-ink-muted" dir="auto" title={seat.owner || ''}>
        {seat.owner || '—'}
      </td>
    </tr>
  )
}

// Admins only: the run mode and every registered agent seat, as the coding
// server last pushed them.
export default function ClaudeFleet() {
  const [data, setData] = useState(null)
  const [error, setError] = useState('')

  const load = useCallback(async () => {
    try {
      setData(await api.claudeFleet())
      setError('')
    } catch (err) {
      setError(err.message)
    }
  }, [])

  useEffect(() => {
    load()
    const id = setInterval(() => {
      if (document.visibilityState === 'visible') load()
    }, REFRESH_MS)
    return () => clearInterval(id)
  }, [load])

  const latest = data?.latest
  const mode = latest?.mode || {}
  const groups = groupSeats(latest?.seats)

  return (
    <section className="rounded-xl border border-hairline bg-surface p-4">
      <div className="flex flex-wrap items-center gap-2">
        <h2 className="text-sm font-semibold">Agent fleet (only admins)</h2>
        {latest && <Chip tone="good">mode {mode.mode}</Chip>}
        {mode.forced_until && (
          <Chip tone="warning" title={mode.forced_by ? `Forced by ${mode.forced_by}` : undefined}>
            forced until {formatDateTime(mode.forced_until)}
          </Chip>
        )}
        {latest?.unregistered > 0 && (
          <Chip tone="critical" title="Agents running without a registry entry">
            UNREGISTERED {latest.unregistered}
          </Chip>
        )}
        {data?.stale && latest && <Chip tone="warning">stale</Chip>}
      </div>
      {error && <p className="mt-2 text-sm text-critical">{error}</p>}
      {data && !latest && <p className="mt-2 text-sm text-ink-muted">No fleet push has reached the hub yet.</p>}
      {latest && (
        <>
          <p className="mt-1 text-xs text-ink-muted" dir="auto">
            {mode.why ? `${mode.why}. ` : ''}
            {mode.since ? `Mode since ${formatDateTime(mode.since)}. ` : ''}
            Last push {formatRelative(latest.received_at)} ({formatDateTime(latest.received_at)}).
          </p>
          <div className="mt-3 flex flex-col gap-4 overflow-x-auto">
            {groups.map((group) => (
              <div key={group.server}>
                <h3 className="text-xs font-semibold uppercase tracking-wide text-ink-secondary">{group.server}</h3>
                <table className="mt-1 w-full text-start text-xs">
                  <thead className="text-ink-muted">
                    <tr>
                      <th className="py-1 pe-3 text-start font-medium">Seat</th>
                      <th className="py-1 pe-3 text-start font-medium">State</th>
                      <th className="py-1 pe-3 text-start font-medium">Account</th>
                      <th className="py-1 pe-3 text-start font-medium">Mode</th>
                      <th className="py-1 pe-3 text-start font-medium">Task or job</th>
                      <th className="py-1 pe-3 text-start font-medium">Last progress</th>
                      <th className="py-1 text-start font-medium">Owner</th>
                    </tr>
                  </thead>
                  {group.roles.map((r) => (
                    <tbody key={r.role}>
                      <tr>
                        <td colSpan={7} className="pt-2 text-[11px] font-semibold text-ink-secondary">
                          {r.role} ({r.seats.length})
                        </td>
                      </tr>
                      {r.seats.map((seat) => (
                        <SeatRow key={seat.name} seat={seat} />
                      ))}
                    </tbody>
                  ))}
                </table>
              </div>
            ))}
          </div>
        </>
      )}
    </section>
  )
}
