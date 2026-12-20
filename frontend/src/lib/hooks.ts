import { DependencyList, useCallback, useEffect, useRef, useState } from 'react'
import { ApiError, api, errorMessage, qs } from './api'

export interface AsyncState<T> {
  data: T | null
  error: string | null
  errorObject: unknown
  loading: boolean
}

export interface AsyncResult<T> extends AsyncState<T> {
  reload: () => void
  setData: (updater: T | ((prev: T | null) => T | null)) => void
}

export function useAsync<T>(
  fetcher: (signal: AbortSignal) => Promise<T>,
  deps: DependencyList,
): AsyncResult<T> {
  const [state, setState] = useState<AsyncState<T>>({
    data: null,
    error: null,
    errorObject: null,
    loading: true,
  })
  const [tick, setTick] = useState(0)
  const fetcherRef = useRef(fetcher)
  fetcherRef.current = fetcher

  useEffect(() => {
    const controller = new AbortController()
    let cancelled = false
    setState((prev) => ({ ...prev, loading: true, error: null, errorObject: null }))
    fetcherRef
      .current(controller.signal)
      .then((data) => {
        if (cancelled) return
        setState({ data, error: null, errorObject: null, loading: false })
      })
      .catch((err) => {
        if (cancelled || (err instanceof DOMException && err.name === 'AbortError')) return
        if (err instanceof ApiError && err.status === 401) {
          setState((prev) => ({ ...prev, loading: false, error: 'Session expired.', errorObject: err }))
          return
        }
        setState((prev) => ({
          ...prev,
          loading: false,
          error: errorMessage(err),
          errorObject: err,
        }))
      })
    return () => {
      cancelled = true
      controller.abort()
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [...deps, tick])

  const reload = useCallback(() => setTick((t) => t + 1), [])
  const setData = useCallback((updater: T | ((prev: T | null) => T | null)) => {
    setState((prev) => ({
      ...prev,
      data: typeof updater === 'function' ? (updater as (p: T | null) => T | null)(prev.data) : updater,
    }))
  }, [])

  return { ...state, reload, setData }
}

export function useDebouncedValue<T>(value: T, delayMs = 300): T {
  const [debounced, setDebounced] = useState(value)
  useEffect(() => {
    const timer = window.setTimeout(() => setDebounced(value), delayMs)
    return () => window.clearTimeout(timer)
  }, [value, delayMs])
  return debounced
}

export function useInterval(callback: () => void, delayMs: number | null): void {
  const saved = useRef(callback)
  saved.current = callback
  useEffect(() => {
    if (delayMs === null) return
    const timer = window.setInterval(() => saved.current(), delayMs)
    return () => window.clearInterval(timer)
  }, [delayMs])
}

export function useDocumentTitle(title: string): void {
  useEffect(() => {
    document.title = `${title} · Steward Control`
  }, [title])
}

export function useSearchParamsQuery(initial: Record<string, string> = {}) {
  const [params, setParams] = useState<Record<string, string>>(initial)
  const update = useCallback((patch: Record<string, string | number | null | undefined>) => {
    setParams((prev) => {
      const next = { ...prev }
      for (const [key, value] of Object.entries(patch)) {
        if (value === null || value === undefined || value === '') delete next[key]
        else next[key] = String(value)
      }
      return next
    })
  }, [])
  return [params, update] as const
}

export function buildQuery(base: string, params: Record<string, string | number | boolean | null | undefined>): string {
  const q = qs(params)
  if (!q) return base
  return `${base}${base.includes('?') ? '&' + q.slice(1) : q}`
}

export function useRefreshOnVisible(reload: () => void): void {
  useEffect(() => {
    const handler = () => {
      if (document.visibilityState === 'visible') reload()
    }
    document.addEventListener('visibilitychange', handler)
    return () => document.removeEventListener('visibilitychange', handler)
  }, [reload])
}

export { api, ApiError, errorMessage }
