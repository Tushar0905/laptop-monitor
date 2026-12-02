// Stale-data detection for live values. Pure, unit-tested.
export type ConnState = 'connecting' | 'connected' | 'reconnecting' | 'offline'
export const STALE_MS = 5000

export interface Staleness {
  stale: boolean
  reason: 'stream-down' | 'silent' | 'no-data' | null
  ageMs: number | null
}

export function staleness(input: { conn: ConnState; lastSystemAt: number | null; now: number; thresholdMs?: number }): Staleness {
  const { conn, lastSystemAt, now, thresholdMs = STALE_MS } = input
  const ageMs = lastSystemAt == null ? null : Math.max(0, now - lastSystemAt)
  if (conn === 'reconnecting' || conn === 'offline') return { stale: true, reason: 'stream-down', ageMs }
  if (lastSystemAt == null) return { stale: conn !== 'connecting', reason: conn === 'connecting' ? null : 'no-data', ageMs }
  if ((ageMs as number) > thresholdMs) return { stale: true, reason: 'silent', ageMs }
  return { stale: false, reason: null, ageMs }
}

export function staleMessage(s: Staleness): string {
  if (!s.stale) return ''
  const age = s.ageMs == null ? '' : ` Last update ${Math.round(s.ageMs / 1000)} s ago.`
  if (s.reason === 'stream-down') return 'Live stream disconnected — values below are stale.' + age
  if (s.reason === 'silent') return 'No live sample received for over 5 s — values below are stale.' + age
  return 'No live data received yet.'
}
