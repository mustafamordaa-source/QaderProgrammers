import { useCallback, useEffect, useState } from 'react'
import { api } from '../api/client'
import { useAuth } from '../auth/AuthContext'
import UserFormModal from '../components/users/UserFormModal'
import PasswordResetModal from '../components/users/PasswordResetModal'
import DeactivateModal from '../components/users/DeactivateModal'
import BotTokensModal from '../components/users/BotTokensModal'
import LoadMore from '../components/LoadMore'
import { formatDate, initials } from '../lib/format'
import { RoleBadges } from '../components/Badges'
import { SIDE_LABELS, isBot } from '../lib/constants'
import { usePagedList } from '../lib/usePagedList'

function StatusBadge({ active }) {
  return (
    <span
      className={`inline-flex items-center gap-1.5 text-[12px] ${
        active ? 'text-ink-secondary' : 'text-ink-muted'
      }`}
    >
      <span
        aria-hidden="true"
        className={`h-1.5 w-1.5 rounded-full ${active ? 'bg-good' : 'bg-baseline'}`}
      />
      {active ? 'Active' : 'Deactivated'}
    </span>
  )
}

const actionClass =
  'rounded-md border border-hairline px-2.5 py-1 text-[11px] text-ink-secondary transition hover:text-ink'

export default function UsersPage() {
  // Leads see the list; only admins change it.
  const { user: currentUser, logout, refreshUser, isAdmin } = useAuth()
  const [search, setSearch] = useState('')
  const [q, setQ] = useState('')
  // Wait until typing stops before asking the server.
  useEffect(() => {
    const timer = setTimeout(() => setQ(search.trim()), 300)
    return () => clearTimeout(timer)
  }, [search])
  // 20 at a time; a new search starts the list over.
  const fetchPage = useCallback((pageNumber, pageSize) => api.adminUsersPage(q, pageNumber, pageSize), [q])
  const {
    items: users,
    setItems: setUsers,
    total,
    loading,
    loadingMore,
    error,
    setError,
    hasMore,
    loadMore,
    reload: load,
  } = usePagedList(fetchPage)

  const [creating, setCreating] = useState(false)
  const [editing, setEditing] = useState(null)
  const [resetting, setResetting] = useState(null)
  const [deactivating, setDeactivating] = useState(null)
  const [tokensFor, setTokensFor] = useState(null)

  function replace(updated) {
    setUsers((current) => current.map((row) => (row.id === updated.id ? updated : row)))
  }

  async function handleCreate(payload) {
    await api.createUser(payload)
    await load()
  }

  async function handleEdit(payload) {
    replace(await api.updateUser(editing.id, payload))
    // Your own roles may have changed; the header and menus follow them.
    if (editing.id === currentUser.id) await refreshUser()
  }

  async function handleReset(password) {
    await api.resetPassword(resetting.id, password)
  }

  async function setActive(row, isActive) {
    const updated = await api.updateUser(row.id, { is_active: isActive })
    replace(updated)
    // Deactivating yourself revokes the token you are holding; every following
    // request would 403, so leave cleanly instead.
    if (!isActive && row.id === currentUser.id) logout()
  }

  // Leads and admins switch one account's log reading on or off.
  async function toggleLogs(row) {
    const updated = await api.setLogsAccess(row.id, row.logs_access === false)
    replace(updated)
    if (row.id === currentUser.id) await refreshUser()
  }

  return (
    <>
      <div className="mb-5 flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold tracking-tight">People</h1>
          <p className="mt-0.5 text-sm text-ink-secondary">
            {total} {total === 1 ? 'account' : 'accounts'}{q ? ' match' : ''}, active ones first.
            Accounts are deactivated, never deleted, so task history stays intact.
            {!isAdmin && ' Only an admin can add or change accounts.'}
          </p>
        </div>
        {isAdmin && (
          <button
            type="button"
            onClick={() => setCreating(true)}
            className="rounded-lg bg-series1 px-4 py-2 text-sm font-medium text-white transition hover:opacity-90"
          >
            Add person or bot
          </button>
        )}
      </div>

      {error && (
        <p
          role="alert"
          className="mb-4 rounded-lg border border-critical/40 px-3 py-2 text-sm text-critical"
        >
          {error}
        </p>
      )}

      <input
        type="search"
        aria-label="Search people by name, handle or email"
        placeholder="Search name, handle or email…"
        dir="auto"
        value={search}
        onChange={(event) => setSearch(event.target.value)}
        className="mb-3 h-9 w-full rounded-lg border border-hairline bg-surface-raised px-3 text-sm outline-none transition focus:border-series1 sm:w-72"
      />

      {loading && users.length === 0 ? (
        <p className="text-sm text-ink-muted">Loading people…</p>
      ) : (
        <div className="overflow-x-auto rounded-xl border border-hairline bg-surface">
          <table className="w-full min-w-[960px] text-sm">
            <thead>
              <tr className="border-b border-hairline text-left">
                {['Name', 'Handle', 'Roles', 'Works on', 'Status', 'Open tasks', 'WIP', 'Added', ''].map((column) => (
                  <th
                    key={column}
                    className="px-4 py-2.5 text-xs font-medium uppercase tracking-wide text-ink-secondary"
                  >
                    {column}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {users.map((row) => {
                const isSelf = row.id === currentUser.id
                const bot = isBot(row)
                return (
                  <tr
                    key={row.id}
                    className={`border-b border-hairline/60 last:border-0 ${
                      row.is_active ? '' : 'opacity-60'
                    }`}
                  >
                    <td className="px-4 py-3">
                      <div className="flex items-center gap-2.5">
                        <span
                          aria-hidden="true"
                          className="grid h-7 w-7 shrink-0 place-items-center rounded-full bg-surface-raised text-[10px] font-semibold text-ink-secondary"
                        >
                          {initials(row.name)}
                        </span>
                        <div className="min-w-0">
                          <div className="font-medium leading-tight">
                            <span dir="auto">{row.name}</span>
                            {isSelf && (
                              <span className="ml-1.5 text-[11px] font-normal text-ink-muted">
                                (you)
                              </span>
                            )}
                          </div>
                          <div className="truncate text-xs leading-tight text-ink-muted">
                            {row.email}
                          </div>
                        </div>
                      </div>
                    </td>
                    <td className="px-4 py-3 text-xs text-ink-secondary">
                      {row.handle ? <span dir="ltr">@{row.handle}</span> : <span className="text-ink-muted">—</span>}
                      {row.github_login && (
                        <div dir="ltr" className="text-[11px] text-ink-muted">
                          GitHub: {row.github_login}
                        </div>
                      )}
                    </td>
                    <td className="px-4 py-3">
                      <RoleBadges user={row} />
                    </td>
                    <td className="px-4 py-3 text-xs text-ink-secondary">
                      {row.sides?.length
                        ? row.sides.map((side) => SIDE_LABELS[side] ?? side).join(', ')
                        : <span className="text-ink-muted">—</span>}
                    </td>
                    <td className="px-4 py-3">
                      <StatusBadge active={row.is_active} />
                    </td>
                    <td className="tabular px-4 py-3 text-ink-secondary">
                      {row.open_task_count}
                    </td>
                    <td className="tabular px-4 py-3 text-ink-secondary">{row.wip_limit}</td>
                    <td className="px-4 py-3 text-xs text-ink-muted">
                      {formatDate(row.created_at)}
                    </td>
                    <td className="px-4 py-3">
                      <div className="flex flex-wrap justify-end gap-1.5">
                        <button
                          type="button"
                          className={actionClass}
                          aria-pressed={row.logs_access !== false}
                          title="Platform logs on the Logs page and through qhub logs"
                          onClick={() => toggleLogs(row).catch((err) => setError(err.message))}
                        >
                          {row.logs_access === false ? 'Logs: off' : 'Logs: on'}
                        </button>
                      {isAdmin && (
                        <>
                          <button type="button" className={actionClass} onClick={() => setEditing(row)}>
                            Edit
                          </button>
                          {bot ? (
                            <button type="button" className={actionClass} onClick={() => setTokensFor(row)}>
                              Tokens
                            </button>
                          ) : (
                            <button
                              type="button"
                              className={actionClass}
                              onClick={() => setResetting(row)}
                            >
                              Reset password
                            </button>
                          )}
                          {row.is_active ? (
                            <button
                              type="button"
                              onClick={() => setDeactivating(row)}
                              className="rounded-md border border-critical/40 px-2.5 py-1 text-[11px] text-critical transition hover:bg-critical/5"
                            >
                              Deactivate
                            </button>
                          ) : (
                            <button
                              type="button"
                              onClick={() =>
                                setActive(row, true).catch((err) => setError(err.message))
                              }
                              className={actionClass}
                            >
                              Reactivate
                            </button>
                          )}
                        </>
                      )}
                      </div>
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      )}
      <LoadMore
        shown={users.length}
        total={total}
        hasMore={hasMore}
        loading={loadingMore}
        onMore={loadMore}
        noun="accounts"
      />

      {creating && (
        <UserFormModal onClose={() => setCreating(false)} onSubmit={handleCreate} />
      )}
      {editing && (
        <UserFormModal user={editing} onClose={() => setEditing(null)} onSubmit={handleEdit} />
      )}
      {resetting && (
        <PasswordResetModal
          user={resetting}
          onClose={() => setResetting(null)}
          onSubmit={handleReset}
        />
      )}
      {tokensFor && <BotTokensModal bot={tokensFor} onClose={() => setTokensFor(null)} />}
      {deactivating && (
        <DeactivateModal
          user={deactivating}
          isSelf={deactivating.id === currentUser.id}
          onClose={() => setDeactivating(null)}
          onConfirm={() => setActive(deactivating, false)}
        />
      )}
    </>
  )
}
