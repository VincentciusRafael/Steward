import {
  Activity,
  CalendarDays,
  Eye,
  EyeOff,
  KeyRound,
  Loader2,
  LockKeyhole,
  Moon,
  ShieldCheck,
  Sun,
  UserCheck,
} from 'lucide-react'
import { FormEvent, useEffect, useState } from 'react'
import { Navigate, useLocation, useNavigate } from 'react-router-dom'
import { useAuth } from '../context/AuthContext'
import { api, errorMessage } from '../lib/api'
import { useDocumentTitle } from '../lib/hooks'
import { useTheme } from '../lib/theme'
import type { AuthConfig } from '../lib/types'

export default function Login() {
  useDocumentTitle('Sign in')
  const { user, login } = useAuth()
  const { theme, toggleTheme } = useTheme()
  const navigate = useNavigate()
  const location = useLocation()
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [showPassword, setShowPassword] = useState(false)
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [config, setConfig] = useState<AuthConfig | null>(null)

  const from = (location.state as { from?: { pathname?: string; search?: string } } | null)?.from
  const target = from?.pathname ? `${from.pathname}${from.search || ''}` : '/'

  useEffect(() => {
    let cancelled = false
    api
      .get<AuthConfig>('/api/auth/config')
      .then((cfg) => {
        if (!cancelled) setConfig(cfg)
      })
      .catch(() => {
        // The login form still works; config is only used for hints.
      })
    return () => {
      cancelled = true
    }
  }, [])

  if (user) return <Navigate to={target} replace />

  const submit = async (emailValue: string, passwordValue: string) => {
    setError(null)
    setSubmitting(true)
    try {
      await login(emailValue.trim(), passwordValue)
      navigate(target, { replace: true })
    } catch (err) {
      setError(errorMessage(err))
    } finally {
      setSubmitting(false)
    }
  }

  const onSubmit = (e: FormEvent) => {
    e.preventDefault()
    if (!email.trim() || !password) {
      setError('Enter your email address and password.')
      return
    }
    void submit(email, password)
  }

  const useDemo = () => {
    if (!config?.demo_credentials) return
    setEmail(config.demo_credentials.email)
    setPassword(config.demo_credentials.password)
    void submit(config.demo_credentials.email, config.demo_credentials.password)
  }

  return (
    <div className="login-page">
      <div className="login-aurora" aria-hidden="true" />
      <button
        type="button"
        className="icon-btn login-theme-btn"
        onClick={toggleTheme}
        aria-label="Toggle color theme"
        title="Toggle color theme"
      >
        {theme === 'dark' ? <Sun size={18} /> : <Moon size={18} />}
      </button>

      <section className="login-hero">
        <div className="login-hero-inner">
          <div className="login-brand">
            <span className="brand-mark brand-mark-lg">
              <ShieldCheck size={26} />
            </span>
            <span className="brand-text">
              <span className="brand-name">Steward</span>
              <span className="brand-sub">AI Agent Control</span>
            </span>
          </div>
          <h1 className="login-headline">
            Your agent runs.
            <br />
            <span className="gradient-text">You stay in control.</span>
          </h1>
          <p className="login-lede">
            A single control room for your email and calendar agent: live run traces, human review of
            held actions, a durable job queue and an immutable audit trail.
          </p>
          <ul className="login-features">
            <li>
              <span className="login-feature-icon">
                <ShieldCheck size={18} />
              </span>
              <div>
                <strong>Safety gates stay in front</strong>
                <span>Sanitizer, sender checks, validation, policy and kill switch gate every tool call.</span>
              </div>
            </li>
            <li>
              <span className="login-feature-icon">
                <UserCheck size={18} />
              </span>
              <div>
                <strong>Human approval for held mail</strong>
                <span>First-time senders and ambiguous requests wait for an operator decision.</span>
              </div>
            </li>
            <li>
              <span className="login-feature-icon">
                <Activity size={18} />
              </span>
              <div>
                <strong>Full execution visibility</strong>
                <span>Inspect every run step, token cost, tool result and chained audit event.</span>
              </div>
            </li>
            <li>
              <span className="login-feature-icon">
                <CalendarDays size={18} />
              </span>
              <div>
                <strong>Calendar, inbox and outbox together</strong>
                <span>Bookings the agent makes appear alongside your own events and replies.</span>
              </div>
            </li>
          </ul>
          <div className="login-hero-footer">
            <LockKeyhole size={14} />
            <span>Secret keys stay on the server. The dashboard only receives redacted operational data.</span>
          </div>
        </div>
      </section>

      <section className="login-panel">
        <div className="login-card">
          <div className="login-card-head">
            <h2>Sign in</h2>
            <p>Access your Steward workspace.</p>
          </div>

          {config?.demo_credentials && (
            <div className="demo-callout">
              <div className="demo-callout-head">
                <KeyRound size={16} />
                <span>Demo workspace</span>
              </div>
              <p>
                This deployment seeded a demo account. You can use{' '}
                <code>{config.demo_credentials.email}</code> to explore the dashboard.
              </p>
              <button type="button" className="btn btn-secondary btn-sm" onClick={useDemo} disabled={submitting}>
                Use demo account
              </button>
            </div>
          )}

          <form onSubmit={onSubmit} className="login-form" noValidate>
            <label className="field">
              <span className="field-label">Email address</span>
              <input
                type="email"
                className="input"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                placeholder="you@company.com"
                autoComplete="username"
                autoFocus
                disabled={submitting}
              />
            </label>
            <label className="field">
              <span className="field-label">Password</span>
              <div className="input-with-action">
                <input
                  type={showPassword ? 'text' : 'password'}
                  className="input"
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  placeholder="Enter your password"
                  autoComplete="current-password"
                  disabled={submitting}
                />
                <button
                  type="button"
                  className="input-action"
                  onClick={() => setShowPassword((v) => !v)}
                  aria-label={showPassword ? 'Hide password' : 'Show password'}
                  tabIndex={-1}
                >
                  {showPassword ? <EyeOff size={16} /> : <Eye size={16} />}
                </button>
              </div>
            </label>

            {error && (
              <div className="form-error" role="alert">
                {error}
              </div>
            )}

            <button type="submit" className="btn btn-primary btn-block btn-lg" disabled={submitting}>
              {submitting ? <Loader2 size={17} className="spin" /> : null}
              {submitting ? 'Signing in…' : 'Sign in to dashboard'}
            </button>
          </form>

          <div className="login-card-foot">
            <span>{config ? `Steward ${config.version} · ${config.environment}` : 'Steward Control'}</span>
            <span>HttpOnly session cookie</span>
          </div>
        </div>
      </section>
    </div>
  )
}
