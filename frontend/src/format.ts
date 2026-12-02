// Number / time formatters. Pure functions (unit-tested).
export const DASH = 'N/A'

const isNum = (n: unknown): n is number => typeof n === 'number' && Number.isFinite(n)

function trim(s: string): string {
  return s.includes('.') ? s.replace(/\.0+$/, '') : s
}

/** Compact count: 1.2K, 3.4M, 5.6B. */
export function fmtNum(n: number | null | undefined, digits = 1): string {
  if (!isNum(n)) return DASH
  const a = Math.abs(n)
  if (a < 1000) return Number.isInteger(n) ? String(n) : trim(n.toFixed(digits))
  const units: [number, string][] = [[1e12, 'T'], [1e9, 'B'], [1e6, 'M'], [1e3, 'K']]
  for (const [v, u] of units) if (a >= v) return trim((n / v).toFixed(digits)) + u
  return String(n)
}

export function fmtInt(n: number | null | undefined): string {
  return isNum(n) ? Math.round(n).toLocaleString('en-US') : DASH
}

const BYTE_UNITS = ['B', 'KiB', 'MiB', 'GiB', 'TiB', 'PiB']
/** Binary-scaled (1024) bytes with IEC labels: 3.4 GiB. */
export function fmtBytes(n: number | null | undefined, digits = 1): string {
  if (!isNum(n)) return DASH
  let v = Math.abs(n), i = 0
  while (v >= 1024 && i < BYTE_UNITS.length - 1) { v /= 1024; i++ }
  const sign = n < 0 ? '-' : ''
  if (i === 0) return `${sign}${Math.round(v)} B`
  return `${sign}${v >= 100 ? v.toFixed(0) : v.toFixed(digits)} ${BYTE_UNITS[i]}`
}

export function fmtRate(bps: number | null | undefined, digits = 1): string {
  return isNum(bps) ? `${fmtBytes(bps, digits)}/s` : DASH
}

/** Compact axis label for rates: 1.2M/s */
export function fmtRateShort(bps: number | null | undefined): string {
  if (!isNum(bps)) return DASH
  return fmtBytes(bps, 1).replace(/ ?i?B$/, '').replace(' ', '') + '/s'
}

export function fmtPct(n: number | null | undefined, digits = 1): string {
  return isNum(n) ? `${n.toFixed(digits)}%` : DASH
}

/** API list-price estimate in USD. */
export function fmtUsd(n: number | null | undefined): string {
  if (!isNum(n)) return DASH
  const a = Math.abs(n)
  if (a === 0) return '$0.00'
  if (a < 0.01) return `$${n.toFixed(4)}`
  if (a < 1) return `$${n.toFixed(3)}`
  return `$${n.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`
}

export function fmtDuration(seconds: number | null | undefined): string {
  if (!isNum(seconds)) return DASH
  let s = Math.max(0, Math.floor(seconds))
  const d = Math.floor(s / 86400); s -= d * 86400
  const h = Math.floor(s / 3600); s -= h * 3600
  const m = Math.floor(s / 60); s -= m * 60
  if (d) return `${d}d ${h}h`
  if (h) return `${h}h ${m}m`
  if (m) return `${m}m ${s}s`
  return `${s}s`
}

/** Relative time: "12s ago", "5m ago", "3h ago", "2d ago". */
export function fmtAgo(ts: number | null | undefined, now = Date.now()): string {
  if (!isNum(ts)) return DASH
  const diff = Math.round((now - ts) / 1000)
  const abs = Math.abs(diff)
  const body = abs < 5 ? 'just now' : abs < 60 ? `${abs}s` : abs < 3600 ? `${Math.floor(abs / 60)}m` : abs < 86400 ? `${Math.floor(abs / 3600)}h` : `${Math.floor(abs / 86400)}d`
  if (body === 'just now') return body
  return diff >= 0 ? `${body} ago` : `in ${body}`
}

/** Local-timezone date/time string. */
export function fmtTime(ts: number | null | undefined, opts?: Intl.DateTimeFormatOptions): string {
  if (!isNum(ts)) return DASH
  return new Date(ts).toLocaleString(undefined, opts ?? { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' })
}
export const fmtClock = (ts: number) => new Date(ts).toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false })
export const fmtHM = (ts: number) => new Date(ts).toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit', hour12: false })
export const fmtDay = (ts: number) => new Date(ts).toLocaleDateString(undefined, { month: 'short', day: 'numeric' })
export const fmtDayHour = (ts: number) => new Date(ts).toLocaleString(undefined, { month: 'short', day: 'numeric', hour: '2-digit', hour12: false })

export function shortId(id: string | null | undefined, n = 8): string {
  return id ? id.slice(0, n) : DASH
}

/** Ratio helper that never divides by zero. */
export function ratio(a: number | null | undefined, b: number | null | undefined): number | null {
  return isNum(a) && isNum(b) && b > 0 ? a / b : null
}
