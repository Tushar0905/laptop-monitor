// Tiny stale-while-revalidate fetch cache (no external deps).
import { useCallback, useEffect, useRef, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { apiGet, ApiError, type Params, qs } from './api'
import { useLive } from './live'

interface Entry { data: any; ts: number }
const cache = new Map<string, Entry>()

export interface QueryOpts {
  refreshMs?: number        // poll interval (paused while document.hidden)
  onUsage?: boolean         // refetch when SSE `usage` fires
  onLive?: boolean          // refetch when SSE `live` fires
  onAlert?: boolean
  skip?: boolean
}
export interface Query<T> { data: T | undefined; error: Error | null; loading: boolean; reload: () => void; updatedAt: number | null }

export function useApi<T = any>(path: string | null, params?: Params, opts: QueryOpts = {}): Query<T> {
  const key = path ? path + qs(params) : null
  const usageV = useLive((s) => (opts.onUsage ? s.usageV : 0))
  const liveV = useLive((s) => (opts.onLive ? s.liveV : 0))
  const alertV = useLive((s) => (opts.onAlert ? s.alertV : 0))
  const [tick, setTick] = useState(0)
  const [state, setState] = useState<{ key: string | null; data: T | undefined; error: Error | null; loading: boolean; at: number | null }>(() => {
    const c = key ? cache.get(key) : undefined
    return { key, data: c?.data, error: null, loading: !c && !!key, at: c?.ts ?? null }
  })
  const prev = useRef<T | undefined>(state.data)
  const reload = useCallback(() => setTick((t) => t + 1), [])

  useEffect(() => {
    if (!key || opts.skip) return
    const ctl = new AbortController()
    const c = cache.get(key)
    setState((s) => ({ key, data: c ? c.data : prev.current, error: null, loading: !c && s.data === undefined, at: c?.ts ?? s.at }))
    apiGet<T>(path as string, params, ctl.signal)
      .then((d) => { cache.set(key, { data: d, ts: Date.now() }); prev.current = d; setState({ key, data: d, error: null, loading: false, at: Date.now() }) })
      .catch((e) => { if (e?.name === 'AbortError') return; setState((s) => ({ ...s, key, error: e instanceof ApiError ? e : new Error(String(e)), loading: false })) })
    return () => ctl.abort()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key, tick, usageV, liveV, alertV, opts.skip])

  useEffect(() => {
    if (!opts.refreshMs || !key) return
    const id = setInterval(() => { if (!document.hidden) setTick((t) => t + 1) }, opts.refreshMs)
    const vis = () => { if (!document.hidden) setTick((t) => t + 1) }
    document.addEventListener('visibilitychange', vis)
    return () => { clearInterval(id); document.removeEventListener('visibilitychange', vis) }
  }, [opts.refreshMs, key])

  return { data: state.data, error: state.error, loading: state.loading, reload, updatedAt: state.at }
}

export interface Modules { claude: boolean; platform?: string; capabilities?: Record<string, boolean> }
/** Optional modules the backend reports (`claude` is only on when ~/.claude/projects exists). */
export function useModules(): Query<Modules> { return useApi<Modules>('/api/modules') }

export function useMinute(): number {
  const [m, setM] = useState(() => Math.floor(Date.now() / 60000))
  useEffect(() => { const id = setInterval(() => setM(Math.floor(Date.now() / 60000)), 30000); return () => clearInterval(id) }, [])
  return m
}

export function useLocalStorage(key: string, initial: string): [string, (v: string) => void] {
  const [v, setV] = useState(() => { try { return localStorage.getItem(key) ?? initial } catch { return initial } })
  const set = (x: string) => { setV(x); try { localStorage.setItem(key, x) } catch { /* ignore */ } }
  return [v, set]
}

/** String state mirrored into the URL query (?key=value); default values are omitted. */
export function useUrlState(key: string, def: string): [string, (v: string) => void] {
  const [sp, setSp] = useSearchParams()
  const v = sp.get(key) ?? def
  const set = useCallback((n: string) => setSp((cur) => { const p = new URLSearchParams(cur); if (n === def || n === '') p.delete(key); else p.set(key, n); return p }, { replace: true }), [setSp, key, def])
  return [v, set]
}
