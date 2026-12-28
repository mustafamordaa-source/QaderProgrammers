import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react'
import { api } from '../../api/client'
import { useAuth } from '../../auth/AuthContext'

const POLL_MS = 30_000

const NO_MESSAGES = { unread: 0, waiting: 0, attention: 0 }

const NotificationsContext = createContext(null)

/**
 * The unread count behind the header bell, and the message counts behind the
 * Messages link ({ unread, waiting, attention }, in threads). Polls every 30 s while someone is
 * signed in and the tab is visible, and again when the window regains focus.
 * Pages that mark notifications read call `refresh` so the bell follows.
 */
export function NotificationsProvider({ children }) {
  const { user } = useAuth()
  const [unread, setUnread] = useState(0)
  const [messages, setMessages] = useState(NO_MESSAGES)
  const signedIn = Boolean(user)
  const latest = useRef(0)

  const refresh = useCallback(async () => {
    if (!signedIn) return
    const id = ++latest.current
    const [bell, threads] = await Promise.allSettled([api.notificationCount(), api.messageCounts()])
    if (id !== latest.current) return
    // A failed call keeps its last count; the next poll tries again.
    if (bell.status === 'fulfilled') setUnread(bell.value.unread ?? 0)
    if (threads.status === 'fulfilled') {
      const next = { ...NO_MESSAGES, ...threads.value }
      // The same numbers keep the same object, so pages do not reload for nothing.
      setMessages((now) => (Object.keys(next).every((k) => next[k] === now[k]) ? now : next))
    }
  }, [signedIn])

  useEffect(() => {
    if (!signedIn) {
      setUnread(0)
      setMessages(NO_MESSAGES)
      return undefined
    }
    refresh()
    const timer = setInterval(() => {
      if (document.visibilityState === 'visible') refresh()
    }, POLL_MS)
    function onFocus() {
      refresh()
    }
    function onVisible() {
      if (document.visibilityState === 'visible') refresh()
    }
    window.addEventListener('focus', onFocus)
    document.addEventListener('visibilitychange', onVisible)
    return () => {
      clearInterval(timer)
      window.removeEventListener('focus', onFocus)
      document.removeEventListener('visibilitychange', onVisible)
      // Drop any answer still in flight.
      latest.current += 1
    }
  }, [signedIn, refresh])

  const value = useMemo(() => ({ unread, setUnread, messages, refresh }), [unread, messages, refresh])
  return <NotificationsContext.Provider value={value}>{children}</NotificationsContext.Provider>
}

export function useNotifications() {
  const context = useContext(NotificationsContext)
  if (!context) throw new Error('useNotifications must be used inside a NotificationsProvider')
  return context
}
