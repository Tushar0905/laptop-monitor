import { useApi, type QueryOpts } from './hooks'
import { useFilters, type Provider } from './filters'
import { useMemo } from 'react'
import { familyOf } from './colors'

/** AI query bound to the global filters (auto-refetches when new usage is ingested). */
export function useAiQuery<T = any>(path: string, extra?: Record<string, any>, forceProvider?: Provider, opts?: QueryOpts) {
  const f = useFilters(forceProvider)
  const params = useMemo(() => ({ ...f.params, ...extra }), [f.params, extra && JSON.stringify(extra)]) // eslint-disable-line react-hooks/exhaustive-deps
  const q = useApi<T>(path, params, { onUsage: true, ...opts })
  return { ...f, q, params }
}

export const sumPoint = (p: any, k: string) => (p?.[k] as number) ?? 0

/** Collapse /api/timeseries series into rows keyed by model for stacked charts. */
export function pivotSeries(series: any[], field = 'total'): { rows: any[]; keys: { key: string; label: string }[] } {
  const rows = new Map<number, any>()
  for (const s of series ?? []) for (const p of s.points ?? []) {
    const r = rows.get(p.t) ?? { t: p.t }
    r[s.key] = p[field] ?? 0
    rows.set(p.t, r)
  }
  return { rows: [...rows.values()].sort((a, b) => a.t - b.t), keys: (series ?? []).map((s) => ({ key: s.key, label: s.label })) }
}

/** Sum of points across all series, by timestamp. */
export function totalsByTime(series: any[]): any[] {
  const rows = new Map<number, any>()
  for (const s of series ?? []) for (const p of s.points ?? []) {
    const r = rows.get(p.t) ?? { t: p.t, input: 0, output: 0, cache_read: 0, cache_write: 0, thinking: 0, total: 0, cost_usd: 0, requests: 0 }
    for (const k of ['input', 'output', 'cache_read', 'cache_write', 'thinking', 'total', 'cost_usd', 'requests']) r[k] += p[k] ?? 0
    rows.set(p.t, r)
  }
  return [...rows.values()].sort((a, b) => a.t - b.t)
}
export { familyOf }
