// Global AI filters, serialised to the URL query string so a refresh keeps them.
import { useCallback, useMemo } from 'react'
import { useSearchParams } from 'react-router-dom'
import { useMinute } from './hooks'

export type Provider = 'combined' | 'claude' | 'fable'
export type RangeKey = 'today' | '24h' | '7d' | '30d' | 'custom'
export interface Filters { provider: Provider; models: string[]; range: RangeKey; from: string; to: string; project: string }

export const DEFAULT_FILTERS: Filters = { provider: 'combined', models: [], range: '7d', from: '', to: '', project: '' }
export const RANGES: { key: RangeKey; label: string }[] = [
  { key: 'today', label: 'Today' }, { key: '24h', label: '24 h' }, { key: '7d', label: '7 days' }, { key: '30d', label: '30 days' }, { key: 'custom', label: 'Custom' },
]
const DATE_RE = /^\d{4}-\d{2}-\d{2}$/

export const isFableModel = (id: string) => id.toLowerCase().includes('fable')
export const providerOf = (id: string): 'claude' | 'fable' => (isFableModel(id) ? 'fable' : 'claude')

/** UI provider -> API `provider` param. */
export function providerToApi(p: Provider): 'all' | 'claude' | 'fable' {
  return p === 'combined' ? 'all' : p
}
export function modelsForProvider(models: string[], p: Provider): string[] {
  return p === 'combined' ? models : models.filter((m) => providerOf(m) === p)
}

export function parseFilters(sp: URLSearchParams): Filters {
  const p = sp.get('provider')
  const r = sp.get('range')
  const provider: Provider = p === 'claude' || p === 'fable' ? p : 'combined'
  let range: RangeKey = r === 'today' || r === '24h' || r === '7d' || r === '30d' || r === 'custom' ? r : '7d'
  const from = DATE_RE.test(sp.get('from') ?? '') ? (sp.get('from') as string) : ''
  const to = DATE_RE.test(sp.get('to') ?? '') ? (sp.get('to') as string) : ''
  if (range === 'custom' && !from) range = '7d'
  return { provider, models: (sp.get('models') ?? '').split(',').filter(Boolean), range, from: range === 'custom' ? from : '', to: range === 'custom' ? to : '', project: sp.get('project') ?? '' }
}

/** Write only non-default values; other (non-filter) params are preserved. */
export function serializeFilters(f: Filters, base?: URLSearchParams): URLSearchParams {
  const sp = new URLSearchParams(base)
  for (const k of ['provider', 'models', 'range', 'from', 'to', 'project']) sp.delete(k)
  if (f.provider !== 'combined') sp.set('provider', f.provider)
  if (f.models.length) sp.set('models', f.models.join(','))
  if (f.range !== DEFAULT_FILTERS.range) sp.set('range', f.range)
  if (f.range === 'custom') { if (f.from) sp.set('from', f.from); if (f.to) sp.set('to', f.to) }
  if (f.project) sp.set('project', f.project)
  return sp
}

const pad = (n: number) => String(n).padStart(2, '0')
export const localDate = (d: Date) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`
const H = 3600_000

/** Filters -> API query parameters. `now` is injected (minute-quantised) so tests and cache keys stay stable. */
export function filtersToParams(f: Filters, now: number, forceProvider?: Provider): Record<string, string | undefined> {
  const prov = forceProvider ?? f.provider
  const out: Record<string, string | undefined> = {}
  if (f.range === 'today') out.from = localDate(new Date(now))
  else if (f.range === '24h') out.from = String(now - 24 * H)
  else if (f.range === '7d') out.from = String(now - 7 * 24 * H)
  else if (f.range === '30d') out.from = String(now - 30 * 24 * H)
  else { out.from = f.from || undefined; out.to = f.to || undefined }
  if (prov !== 'combined') out.provider = providerToApi(prov)
  const models = modelsForProvider(f.models, prov)
  if (models.length) out.models = models.join(',')
  if (f.project) out.project = f.project
  return out
}

export function useFilters(forceProvider?: Provider) {
  const [sp, setSp] = useSearchParams()
  const minute = useMinute()
  const filters = useMemo(() => parseFilters(sp), [sp])
  const setFilters = useCallback((patch: Partial<Filters>) => {
    setSp((cur) => serializeFilters({ ...parseFilters(cur), ...patch }, cur), { replace: true })
  }, [setSp])
  const params = useMemo(() => filtersToParams(filters, minute * 60000, forceProvider), [filters, minute, forceProvider])
  return { filters, setFilters, params, effectiveProvider: forceProvider ?? filters.provider }
}
