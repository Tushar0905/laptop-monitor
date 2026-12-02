// One shared EventSource (/api/stream) held in an external store; components subscribe to slices only.
import { createContext, useContext, useEffect, useMemo, useState, useSyncExternalStore, type ReactNode } from 'react'
import { apiGet, type SysLatest } from './api'
import { staleness, type ConnState, type Staleness } from './stale'

export const RING_MAX = 900
export interface RingPoint { t: number; [k: string]: number | null }
export interface ProcsEvent { ts: number; top_cpu: any[]; top_mem: any[] }

export interface LiveState {
  conn: ConnState
  lastMsgAt: number | null
  lastSystemAt: number | null
  system: SysLatest | null
  procs: ProcsEvent | null
  usageV: number; liveV: number; alertV: number; healthV: number; ringV: number
  failures: number
}

const init: LiveState = { conn: 'connecting', lastMsgAt: null, lastSystemAt: null, system: null, procs: null, usageV: 0, liveV: 0, alertV: 0, healthV: 0, ringV: 0, failures: 0 }

/** Convert an SSE/REST system snapshot into a ring-buffer point (same keys as /api/system/series). */
export function pointFromSnapshot(s: SysLatest): RingPoint {
  const g = s.gpu?.devices?.find((d) => d.utilization != null) ?? s.gpu?.devices?.find((d) => d.vram_total != null)
  return {
    t: s.ts, cpu: s.cpu?.total ?? null, load1: s.cpu?.load?.[0] ?? null, cpu_temp: s.cpu?.temp_c ?? null, freq: s.cpu?.freq_mhz ?? null,
    user: s.cpu?.user ?? null, system: s.cpu?.system ?? null, iowait: s.cpu?.iowait ?? null,
    mem_pct: s.mem?.percent ?? null, mem_used: s.mem?.used ?? null, swap_pct: s.mem?.swap_percent ?? null,
    net_rx: s.net?.rx_bps ?? null, net_tx: s.net?.tx_bps ?? null, disk_read: s.disk_io?.read_bps ?? null, disk_write: s.disk_io?.write_bps ?? null,
    gpu_util: g?.utilization ?? null, gpu_mem_pct: g && g.vram_total && g.vram_used != null ? (g.vram_used / g.vram_total) * 100 : null,
    gpu_temp: g?.temp_c ?? null, gpu_power: g?.power_w ?? null, battery_pct: s.battery?.percent ?? null, psi_mem: s.pressure?.memory_some_avg10 ?? null,
    cpu_core_max: s.thermal?.cpu_core_max_c ?? null, pch_temp: s.thermal?.pch_c ?? null, acpi_temp: s.thermal?.acpi_c ?? null, nvme_temp: s.thermal?.nvme_c ?? null, wifi_temp: s.thermal?.wifi_c ?? null,
    throttle_pct: s.thermal?.throttle?.package_time_pct ?? null, cpu_power: s.thermal?.package_power_w ?? null,
  }
}

/** Merge helper: dedupe by t, sort ascending, cap length. */
export function mergeRing(base: RingPoint[], incoming: RingPoint[], max = RING_MAX): RingPoint[] {
  const m = new Map<number, RingPoint>()
  for (const p of base) m.set(p.t, p)
  for (const p of incoming) m.set(p.t, p)
  const out = [...m.values()].sort((a, b) => a.t - b.t)
  return out.length > max ? out.slice(out.length - max) : out
}

export class LiveStore {
  state: LiveState = init
  ring: RingPoint[] = []
  private subs = new Set<() => void>()
  private es: EventSource | null = null
  private timer: ReturnType<typeof setTimeout> | null = null
  private watchdog: ReturnType<typeof setInterval> | null = null
  private started = false

  subscribe = (fn: () => void) => { this.subs.add(fn); return () => { this.subs.delete(fn) } }
  getState = () => this.state
  private set(p: Partial<LiveState>) { this.state = { ...this.state, ...p }; this.subs.forEach((f) => f()) }

  start() {
    if (this.started) return
    this.started = true
    this.connect()
    this.watchdog = setInterval(() => {
      const s = this.state
      // EventSource heartbeats are comments (invisible), but `system` fires every ~1 s; 12 s of silence => force reconnect.
      if (this.es && s.conn === 'connected' && s.lastMsgAt && Date.now() - s.lastMsgAt > 12000) this.reconnect()
    }, 3000)
  }
  stop() {
    this.started = false
    this.es?.close(); this.es = null
    if (this.timer) clearTimeout(this.timer)
    if (this.watchdog) clearInterval(this.watchdog)
  }

  private async seed() {
    try {
      const r = await apiGet<{ points: RingPoint[] }>('/api/system/series', { seconds: RING_MAX })
      this.ring = mergeRing(r.points ?? [], this.ring)
      this.set({ ringV: this.state.ringV + 1 })
    } catch { /* ring will fill from SSE */ }
  }

  private reconnect() {
    this.es?.close(); this.es = null
    const f = this.state.failures + 1
    this.set({ conn: f >= 3 ? 'offline' : 'reconnecting', failures: f })
    if (this.timer) clearTimeout(this.timer)
    this.timer = setTimeout(() => this.connect(), Math.min(10000, 1000 * 2 ** Math.min(f - 1, 4)))
  }

  private connect() {
    if (!this.started || typeof EventSource === 'undefined') { if (typeof EventSource === 'undefined') this.set({ conn: 'offline' }); return }
    const es = new EventSource('/api/stream')
    this.es = es
    const touch = () => ({ lastMsgAt: Date.now() })
    es.onopen = () => { this.set({ conn: 'connected', failures: 0, ...touch() }); void this.seed() }
    es.onerror = () => { if (this.es === es) this.reconnect() }
    es.addEventListener('system', (e) => {
      try {
        const s = JSON.parse((e as MessageEvent).data) as SysLatest
        const p = pointFromSnapshot(s)
        const last = this.ring[this.ring.length - 1]
        if (!last || p.t > last.t) { this.ring.push(p); if (this.ring.length > RING_MAX) this.ring.splice(0, this.ring.length - RING_MAX) }
        // staleness is judged on local receipt time (robust to clock skew)
        this.set({ system: s, lastSystemAt: Date.now(), lastMsgAt: Date.now(), conn: 'connected', ringV: this.state.ringV + 1 })
      } catch { /* ignore malformed */ }
    })
    es.addEventListener('procs', (e) => { try { this.set({ procs: JSON.parse((e as MessageEvent).data), ...touch() }) } catch { /* ignore */ } })
    es.addEventListener('usage', () => this.set({ usageV: this.state.usageV + 1, ...touch() }))
    es.addEventListener('live', () => this.set({ liveV: this.state.liveV + 1, ...touch() }))
    es.addEventListener('alert', () => this.set({ alertV: this.state.alertV + 1, ...touch() }))
    es.addEventListener('health', () => this.set({ healthV: this.state.healthV + 1, ...touch() }))
  }
}

export const liveStore = new LiveStore()
const Ctx = createContext<LiveStore>(liveStore)

export function LiveProvider({ children }: { children: ReactNode }) {
  useEffect(() => { liveStore.start(); return () => liveStore.stop() }, [])
  return <Ctx.Provider value={liveStore}>{children}</Ctx.Provider>
}

/** Subscribe to a slice of the live state; selector must return a referentially stable value when unchanged. */
export function useLive<T>(selector: (s: LiveState) => T): T {
  const store = useContext(Ctx)
  return useSyncExternalStore(store.subscribe, () => selector(store.getState()))
}

export function useNow(intervalMs = 1000): number {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => { const id = setInterval(() => setNow(Date.now()), intervalMs); return () => clearInterval(id) }, [intervalMs])
  return now
}

export function useStale(): Staleness & { conn: ConnState; lastSystemAt: number | null; now: number } {
  const conn = useLive((s) => s.conn)
  const lastSystemAt = useLive((s) => s.lastSystemAt)
  const now = useNow(1000)
  return { ...staleness({ conn, lastSystemAt, now }), conn, lastSystemAt, now }
}

/** Last `seconds` of ring points (seeded from REST, appended from SSE). Re-renders at ~1 Hz. */
export function useRing(seconds = 300): RingPoint[] {
  const store = useContext(Ctx)
  const v = useLive((s) => s.ringV)
  return useMemo(() => {
    const r = store.ring
    if (!r.length) return []
    const cutoff = r[r.length - 1].t - seconds * 1000
    let i = 0
    while (i < r.length && r[i].t < cutoff) i++
    return r.slice(i)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [v, seconds, store])
}
