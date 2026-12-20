import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from 'react'
import { api, errorMessage } from '../lib/api'
import type { AuthMe, Capabilities, LoginResponse, User } from '../lib/types'

interface AuthContextValue {
  user: User | null
  capabilities: Capabilities | null
  loading: boolean
  loginError: string | null
  login: (email: string, password: string) => Promise<LoginResponse>
  signup: (email: string, password: string, name?: string) => Promise<LoginResponse>
  logout: () => Promise<void>
  can: (capability: keyof Capabilities) => boolean
}

const AuthContext = createContext<AuthContextValue | null>(null)

const EMPTY_CAPS: Capabilities = {
  read: false,
  control: false,
  review: false,
  inbox: false,
  calendar: false,
  integrations: false,
  settings: false,
  users: false,
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<User | null>(null)
  const [capabilities, setCapabilities] = useState<Capabilities | null>(null)
  const [loading, setLoading] = useState(true)
  const [loginError, setLoginError] = useState<string | null>(null)

  useEffect(() => {
    let cancelled = false
    api
      .get<AuthMe>('/api/auth/me')
      .then((me) => {
        if (cancelled) return
        setUser(me.user)
        setCapabilities(me.capabilities)
      })
      .catch(() => {
        if (cancelled) return
        setUser(null)
        setCapabilities(null)
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [])

  useEffect(() => {
    const onUnauthorized = () => {
      setUser(null)
      setCapabilities(null)
    }
    window.addEventListener('steward:unauthorized', onUnauthorized)
    return () => window.removeEventListener('steward:unauthorized', onUnauthorized)
  }, [])

  const login = useCallback(async (email: string, password: string) => {
    setLoginError(null)
    try {
      const res = await api.post<LoginResponse>('/api/auth/login', { email, password })
      setUser(res.user)
      setCapabilities(res.capabilities)
      return res
    } catch (err) {
      const message = errorMessage(err)
      setLoginError(message)
      throw err
    }
  }, [])

  const signup = useCallback(async (email: string, password: string, name?: string) => {
    setLoginError(null)
    try {
      const res = await api.post<LoginResponse>('/api/auth/signup', { email, password, name })
      setUser(res.user)
      setCapabilities(res.capabilities)
      return res
    } catch (err) {
      const message = errorMessage(err)
      setLoginError(message)
      throw err
    }
  }, [])

  const logout = useCallback(async () => {
    try {
      await api.post('/api/auth/logout')
    } catch {
      // Clearing local state is still the right thing even if the request fails.
    }
    setUser(null)
    setCapabilities(null)
    setLoginError(null)
  }, [])

  const can = useCallback(
    (capability: keyof Capabilities) => Boolean((capabilities || EMPTY_CAPS)[capability]),
    [capabilities],
  )

  const value = useMemo<AuthContextValue>(
    () => ({ user, capabilities, loading, loginError, login, signup, logout, can }),
    [user, capabilities, loading, loginError, login, signup, logout, can],
  )

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext)
  if (!ctx) throw new Error('useAuth must be used inside AuthProvider')
  return ctx
}

export function clearLoginError(): void {
  // Kept for compatibility with components that clear errors on input.
}
