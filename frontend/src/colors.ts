// Consistent palette: Claude = orange/amber family, Fable = violet, laptop = cool hues, red/amber only for warnings.
import { isFableModel } from './filters'

export const C = {
  claude: '#fb923c', fable: '#a78bfa',
  cpu: '#22d3ee', mem: '#60a5fa', swap: '#5eead4', temp: '#2dd4bf', gpu: '#38bdf8', rx: '#22d3ee', tx: '#818cf8', diskR: '#2dd4bf', diskW: '#60a5fa', load: '#93c5fd',
  input: '#fbbf24', output: '#fb923c', cacheRead: '#a3a3a3', cacheWrite: '#f97316', thinking: '#e879f9',
  warn: '#fbbf24', bad: '#f87171', ok: '#34d399', grid: 'rgb(var(--line))',
}

const FAMILY: Record<string, string[]> = {
  opus: ['#ea580c', '#c2410c', '#fdba74'],
  sonnet: ['#f59e0b', '#d97706', '#fcd34d'],
  haiku: ['#fb923c', '#fed7aa', '#fdba74'],
  fable: ['#8b5cf6', '#a78bfa', '#c4b5fd'],
  other: ['#94a3b8', '#cbd5e1', '#64748b'],
}
export function familyOf(model: string): keyof typeof FAMILY {
  const m = model.toLowerCase()
  if (isFableModel(m)) return 'fable'
  if (m.includes('opus')) return 'opus'
  if (m.includes('sonnet')) return 'sonnet'
  if (m.includes('haiku')) return 'haiku'
  return 'other'
}
/** Colour for a model; `all` (sorted list of every model on screen) disambiguates models in the same family. */
export function modelColor(model: string, all: string[] = []): string {
  const fam = familyOf(model)
  const same = [...new Set(all.concat(model))].filter((m) => familyOf(m) === fam).sort().reverse()
  return FAMILY[fam][Math.max(0, same.indexOf(model)) % FAMILY[fam].length]
}
export const providerColor = (p: 'claude' | 'fable') => (p === 'fable' ? C.fable : C.claude)

export function thresholdColor(pct: number | null | undefined, warn = 75, bad = 90): string {
  if (pct == null) return 'rgb(var(--faint))'
  return pct >= bad ? C.bad : pct >= warn ? C.warn : C.ok
}

/** Temperature colour by headroom to critical: >=90 red, >=80 amber, else ok; null -> muted. */
export function tempColor(c: number | null | undefined): string {
  if (c == null) return 'rgb(var(--faint))'
  return c >= 90 ? C.bad : c >= 80 ? C.warn : C.ok
}
export type TempLevel = 'bad' | 'warn' | 'ok' | 'na'
export const tempLevel = (c: number | null | undefined): TempLevel => (c == null ? 'na' : c >= 90 ? 'bad' : c >= 80 ? 'warn' : 'ok')
