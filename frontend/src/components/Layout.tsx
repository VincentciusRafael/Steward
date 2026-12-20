import {
  Activity,
  CalendarDays,
  ClipboardCheck,
  LayoutDashboard,
  ListChecks,
  LogOut,
  Mail,
  Menu,
  Moon,
  ScrollText,
  Settings,
  ShieldCheck,
  Sun,
  X,
  type LucideIcon,
} from 'lucide-react'
import { useEffect, useState } from 'react'
import { Link, NavLink, Outlet, useLocation, useNavigate } from 'react-router-dom'
import { useAuth } from '../context/AuthContext'
import { api } from '../lib/api'
import { statusTone, titleCase } from '../lib/format'
import { useAsync, useInterval } from '../lib/hooks'
import { useTheme } from '../lib/theme'
import type { AgentStatus, AuthConfig, ReviewList } from '../lib/types'

interface NavItem {
  to: string
  label: string
  icon: LucideIcon
  end?: boolean
  badge?: number
}

const PRIMARY: NavItem[] = [
  { to: '/', label: 'Overview', icon: LayoutDashboard, end: true },
  { to: '/agent', label: 'Agent Monitor', icon: Activity },
  { to: '/runs', label: 'Runs History', icon: ListChecks },
  { to: '/inbox', label: 'Email Inbox', icon: Mail },
  { to: '/reviews', label: 'Human Review', icon: ClipboardCheck },
  { to: '/calendar', label: 'Calendar', icon: CalendarDays },
]

const SECONDARY: NavItem[] = [
  { to: '/audit', label: 'Audit Logs', icon: ScrollText },
  { to: '/settings', label: 'Settings', icon: Settings },
]

function pageTitle(pathname: string): string {
  if (pathname === '/') return 'Overview'
  if (pathname.startsWith('/agent')) return 'Agent Monitor'
  if (pathname.startsWith('/runs/')) return 'Run Detail'
  if (pathname.startsWith('/runs')) return 'Runs History'
  if (pathname.startsWith('/inbox/')) return 'Message Detail'
  if (pathname.startsWith('/inbox')) return 'Email Inbox'
  if (pathname.startsWith('/reviews')) return 'Human Review'
  if (pathname.startsWith('/calendar')) return 'Calendar'
  if (pathname.startsWith('/audit')) return 'Audit Logs'
  if (pathname.startsWith('/settings')) return 'Settings'
  return 'Overview'
}

export default function Layout() {
  const { user, logout } = useAuth()
  const { theme, toggleTheme } = useTheme()
  const location = useLocation()
  const navigate = useNavigate()
  const [sidebarOpen, setSidebarOpen] = useState(false)

  const status = useAsync<AgentStatus>((signal) => api.get('/api/agent/status', { signal }), [])
  const reviews = useAsync<ReviewList>(
    (signal) => api.get('/api/reviews?status=pending&limit=1', { signal }),
    [],
  )
  const config = useAsync<AuthConfig>((signal) => api.get('/api/auth/config', { signal }), [])

  useInterval(() => {
    status.reload()
    reviews.reload()
  }, 15000)

  useEffect(() => {
    setSidebarOpen(false)
  }, [location.pathname])

  useEffect(() => {
    if (!sidebarOpen) return
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setSidebarOpen(false)
    }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [sidebarOpen])

  const pending = reviews.data?.pending ?? 0
  const agentStatus = status.data?.status || 'unknown'
  const environment = config.data?.environment || ''

  const handleLogout = async () => {
    await logout()
    navigate('/login', { replace: true })
  }

  const renderNav = (items: NavItem[]) =>
    items.map((item) => {
      const Icon = item.icon
      const badge = item.to === '/reviews' ? pending : item.badge
      return (
        <NavLink
          key={item.to}
          to={item.to}
          end={item.end}
          className={({ isActive }) => `nav-link ${isActive ? 'nav-link-active' : ''}`}
        >
          <Icon size={18} />
          <span className="nav-label">{item.label}</span>
          {badge !== undefined && badge > 0 && <span className="nav-badge">{badge > 99 ? '99+' : badge}</span>}
        </NavLink>
      )
    })

  return (
    <div className="app-shell">
      {sidebarOpen && <div className="sidebar-overlay" onClick={() => setSidebarOpen(false)} />}
      <aside className={`sidebar ${sidebarOpen ? 'sidebar-open' : ''}`}>
        <div className="sidebar-brand-row">
          <Link to="/" className="brand">
            <span className="brand-mark">
              <ShieldCheck size={22} />
            </span>
            <span className="brand-text">
              <span className="brand-name">Steward</span>
              <span className="brand-sub">Agent Control</span>
            </span>
          </Link>
          <button
            type="button"
            className="icon-btn sidebar-close"
            onClick={() => setSidebarOpen(false)}
            aria-label="Close navigation"
          >
            <X size={18} />
          </button>
        </div>

        <nav className="sidebar-nav" aria-label="Primary navigation">
          <div className="nav-section-label">Operate</div>
          {renderNav(PRIMARY)}
          <div className="nav-section-label">Govern</div>
          {renderNav(SECONDARY)}
        </nav>

        <div className="sidebar-footer">
          <div className="sidebar-status-card">
            <span className={`status-dot status-${statusTone(agentStatus)}`} />
            <div className="sidebar-status-text">
              <span className="sidebar-status-label">Agent</span>
              <span className="sidebar-status-value">{titleCase(agentStatus)}</span>
            </div>
            <Link to="/agent" className="sidebar-status-link">
              Manage
            </Link>
          </div>

          <div className="sidebar-user">
            <div className="avatar">{(user?.name || user?.email || '?').slice(0, 2).toUpperCase()}</div>
            <div className="sidebar-user-info">
              <span className="sidebar-user-name">{user?.name || 'Account'}</span>
              <span className="sidebar-user-email">{user?.email}</span>
            </div>
            <div className="sidebar-user-actions">
              <button
                type="button"
                className="icon-btn"
                onClick={toggleTheme}
                title={theme === 'dark' ? 'Switch to light theme' : 'Switch to dark theme'}
                aria-label="Toggle theme"
              >
                {theme === 'dark' ? <Sun size={17} /> : <Moon size={17} />}
              </button>
              <button type="button" className="icon-btn" onClick={() => void handleLogout()} title="Sign out" aria-label="Sign out">
                <LogOut size={17} />
              </button>
            </div>
          </div>
        </div>
      </aside>

      <div className="app-main">
        <header className="topbar">
          <div className="topbar-left">
            <button
              type="button"
              className="icon-btn mobile-menu-btn"
              onClick={() => setSidebarOpen(true)}
              aria-label="Open navigation"
            >
              <Menu size={20} />
            </button>
            <span className="topbar-crumb">Workspace</span>
            <span className="topbar-sep">/</span>
            <span className="topbar-title">{pageTitle(location.pathname)}</span>
          </div>
          <div className="topbar-right">
            {environment && <span className="topbar-env">{environment}</span>}
            <Link to="/agent" className={`topbar-status status-chip-${statusTone(agentStatus)}`}>
              <span className={`status-dot status-${statusTone(agentStatus)}`} />
              <span>{titleCase(agentStatus)}</span>
            </Link>
            <button
              type="button"
              className="icon-btn topbar-theme"
              onClick={toggleTheme}
              aria-label="Toggle theme"
              title="Toggle theme"
            >
              {theme === 'dark' ? <Sun size={17} /> : <Moon size={17} />}
            </button>
          </div>
        </header>

        <main className="page-container">
          <Outlet />
        </main>
      </div>
    </div>
  )
}
