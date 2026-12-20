import { Component, type ErrorInfo, type ReactNode } from 'react'
import { BrowserRouter, Link, Navigate, Route, Routes, useLocation } from 'react-router-dom'
import { ShieldAlert } from 'lucide-react'
import Layout from './components/Layout'
import { Spinner } from './components/ui'
import { AuthProvider, useAuth } from './context/AuthContext'
import { ToastProvider } from './context/ToastContext'
import AgentMonitor from './pages/AgentMonitor'
import Audit from './pages/Audit'
import Calendar from './pages/Calendar'
import Inbox from './pages/Inbox'
import InboxDetail from './pages/InboxDetail'
import Login from './pages/Login'
import Overview from './pages/Overview'
import Reviews from './pages/Reviews'
import RunDetail from './pages/RunDetail'
import Runs from './pages/Runs'
import Settings from './pages/Settings'

function ProtectedRoute({ children }: { children: ReactNode }) {
  const { user, loading } = useAuth()
  const location = useLocation()

  if (loading) {
    return (
      <div className="screen-loader" role="status" aria-live="polite">
        <div className="screen-loader-inner">
          <Spinner size={26} />
          <span>Checking your session…</span>
        </div>
      </div>
    )
  }

  if (!user) {
    return <Navigate to="/login" replace state={{ from: location }} />
  }

  return <>{children}</>
}

function NotFound() {
  return (
    <div className="not-found">
      <div className="not-found-code">404</div>
      <h1>Page not found</h1>
      <p>The page you were looking for does not exist in the Steward dashboard.</p>
      <Link to="/" className="btn btn-primary">
        Back to overview
      </Link>
    </div>
  )
}

class ErrorBoundary extends Component<{ children: ReactNode }, { error: Error | null }> {
  state: { error: Error | null } = { error: null }

  static getDerivedStateFromError(error: Error) {
    return { error }
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error('Dashboard render error', error, info.componentStack)
  }

  render() {
    if (this.state.error) {
      return (
        <div className="not-found">
          <div className="error-state-icon">
            <ShieldAlert size={26} />
          </div>
          <h1>Something went wrong</h1>
          <p>An unexpected error stopped this page from rendering. Your data has not been changed.</p>
          <button type="button" className="btn btn-primary" onClick={() => window.location.reload()}>
            Reload dashboard
          </button>
        </div>
      )
    }
    return this.props.children
  }
}

export default function App() {
  return (
    <ErrorBoundary>
      <BrowserRouter>
        <AuthProvider>
          <ToastProvider>
            <Routes>
              <Route path="/login" element={<Login />} />
              <Route
                element={
                  <ProtectedRoute>
                    <Layout />
                  </ProtectedRoute>
                }
              >
                <Route path="/" element={<Overview />} />
                <Route path="/agent" element={<AgentMonitor />} />
                <Route path="/runs" element={<Runs />} />
                <Route path="/runs/:runId" element={<RunDetail />} />
                <Route path="/inbox" element={<Inbox />} />
                <Route path="/inbox/:inboxId" element={<InboxDetail />} />
                <Route path="/reviews" element={<Reviews />} />
                <Route path="/calendar" element={<Calendar />} />
                <Route path="/audit" element={<Audit />} />
                <Route path="/settings" element={<Settings />} />
                <Route path="*" element={<NotFound />} />
              </Route>
            </Routes>
          </ToastProvider>
        </AuthProvider>
      </BrowserRouter>
    </ErrorBoundary>
  )
}
