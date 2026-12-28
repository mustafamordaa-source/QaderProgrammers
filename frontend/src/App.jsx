import { Navigate, Route, Routes, useParams } from 'react-router-dom'
import { AuthProvider } from './auth/AuthContext'
import ProtectedRoute from './auth/ProtectedRoute'
import AppShell from './components/AppShell'
import LoginPage from './pages/LoginPage'
import BoardPage from './pages/BoardPage'
import KpiPage from './pages/KpiPage'
import UsersPage from './pages/UsersPage'
import InboxPage from './pages/InboxPage'
import SettingsPage from './pages/SettingsPage'
import DocumentsPage from './pages/DocumentsPage'
import GuidePage from './pages/GuidePage'
import AreasPage from './pages/AreasPage'
import LogsPage from './pages/LogsPage'
import ClaudeLoginsPage from './pages/ClaudeLoginsPage'
import FeedbackPage from './pages/FeedbackPage'
import MessagesPage from './pages/MessagesPage'
import { parseTaskRef } from './lib/constants'

/** /t/12 or /t/HUB-12 (short link; /tasks is an API prefix): open that task's dialog on the board. */
function TaskLinkRedirect() {
  const { ref } = useParams()
  const id = parseTaskRef(ref)
  return <Navigate to={id ? `/board?task=${id}` : '/board'} replace />
}

export default function App() {
  return (
    <AuthProvider>
      <Routes>
        <Route path="/login" element={<LoginPage />} />
        <Route
          element={
            <ProtectedRoute>
              <AppShell />
            </ProtectedRoute>
          }
        >
          <Route path="/board" element={<BoardPage />} />
          <Route path="/t/:ref" element={<TaskLinkRedirect />} />
          <Route path="/inbox" element={<InboxPage />} />
          <Route path="/documents" element={<DocumentsPage />} />
          <Route path="/metrics" element={<KpiPage />} />
          <Route
            path="/people"
            element={
              <ProtectedRoute leadOnly>
                <UsersPage />
              </ProtectedRoute>
            }
          />
          <Route path="/settings" element={<SettingsPage />} />
          <Route path="/guide" element={<GuidePage />} />
          <Route path="/area-list" element={<AreasPage />} />
          {/* /logs is the API path, so the page lives at /server-logs. */}
          <Route path="/server-logs" element={<LogsPage />} />
          <Route path="/shared-logins" element={<ClaudeLoginsPage />} />
          {/* /feedback is the API path, so the page lives at /team-feedback. */}
          <Route path="/team-feedback" element={<FeedbackPage />} />
          {/* /messages is the API path, so the page lives at /team-messages. */}
          <Route path="/team-messages" element={<MessagesPage />} />
        </Route>
        <Route path="*" element={<Navigate to="/board" replace />} />
      </Routes>
    </AuthProvider>
  )
}
