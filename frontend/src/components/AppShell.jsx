import { useEffect, useState } from 'react'
import { NavLink, Outlet } from 'react-router-dom'
import { api } from '../api/client'
import { useAuth } from '../auth/AuthContext'
import { initials } from '../lib/format'
import { ROLE_LABELS } from '../lib/constants'
import { useFeedbackVisible } from '../lib/feedback'
import ThemeToggle from './ThemeToggle'
import NotificationBell from './notifications/NotificationBell'
import { NotificationsProvider } from './notifications/NotificationsContext'

function navClass({ isActive }) {
  return [
    'rounded-lg px-3 py-1.5 text-sm font-medium transition',
    isActive ? 'bg-surface-raised text-ink' : 'text-ink-secondary hover:text-ink',
  ].join(' ')
}

export default function AppShell() {
  const { user, logout, isLead, isMember, isAdmin, roles } = useAuth()
  // Shared Claude accounts: admins always; people with the member or lead role
  // once an admin has shown the page to the team (the API decides which accounts).
  const [claudeVisible, setClaudeVisible] = useState(false)
  useEffect(() => {
    if (isAdmin) return undefined
    let live = true
    api
      .claudeVisibility()
      .then((r) => live && setClaudeVisible(!!r?.visible))
      .catch(() => {
        /* no link when the hub cannot say */
      })
    return () => {
      live = false
    }
  }, [isAdmin, user?.id])
  const canUseClaude = isAdmin || (claudeVisible && (isLead || roles?.includes('member')))
  // The feedback board: admins always; everyone else once an admin has shown it.
  const canSeeFeedback = useFeedbackVisible(user, isAdmin)
  // Members, leads and admins read platform logs unless a lead switched it off.
  const canReadLogs = (isLead || isMember) && user?.logs_access !== false

  return (
    <NotificationsProvider>
      <div className="min-h-screen">
        <header className="sticky top-0 z-20 border-b border-hairline bg-surface/90 backdrop-blur">
          <div className="mx-auto flex max-w-[1400px] items-center gap-4 px-4 py-3 sm:px-6">
            <span className="text-base font-semibold tracking-tight">TaskFlow</span>

            <nav className="flex flex-wrap items-center gap-1">
              <NavLink to="/board" className={navClass}>
                Board
              </NavLink>
              <NavLink to="/area-list" className={navClass}>
                Areas
              </NavLink>
              <NavLink to="/inbox" className={navClass}>
                Inbox
              </NavLink>
              <NavLink to="/documents" className={navClass}>
                Documents
              </NavLink>
              {canSeeFeedback && (
                <NavLink to="/team-feedback" className={navClass}>
                  Feedback
                </NavLink>
              )}
              {canUseClaude && (
                <NavLink to="/shared-logins" className={navClass}>
                  Claude logins
                </NavLink>
              )}
              <NavLink to="/metrics" className={navClass}>
                {isLead ? 'Team KPIs' : 'My KPIs'}
              </NavLink>
              {isLead && (
                <NavLink to="/people" className={navClass}>
                  People
                </NavLink>
              )}
              {canReadLogs && (
                <NavLink to="/server-logs" className={navClass}>
                  Logs
                </NavLink>
              )}
              <NavLink to="/settings" className={navClass}>
                Settings
              </NavLink>
              <NavLink to="/guide" className={navClass}>
                Guide
              </NavLink>
            </nav>

            <div className="ml-auto flex items-center gap-3">
              <NotificationBell />
              <ThemeToggle />
              <div className="hidden text-right sm:block">
                <div dir="auto" className="text-sm font-medium leading-tight">{user?.name}</div>
                <div className="text-xs leading-tight text-ink-muted">
                  {roles.map((role) => ROLE_LABELS[role] ?? role).join(' · ')}
                </div>
              </div>
              <span
                aria-hidden="true"
                className="grid h-8 w-8 place-items-center rounded-full bg-surface-raised text-xs font-semibold text-ink-secondary"
              >
                {initials(user?.name)}
              </span>
              <button
                type="button"
                onClick={logout}
                className="rounded-lg border border-hairline px-3 py-1.5 text-sm text-ink-secondary transition hover:text-ink"
              >
                Sign out
              </button>
            </div>
          </div>
        </header>

        <main className="mx-auto max-w-[1400px] px-4 py-6 sm:px-6">
          <Outlet />
        </main>
      </div>
    </NotificationsProvider>
  )
}
