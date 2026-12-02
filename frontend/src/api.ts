// Typed fetch helpers. Mutating requests carry the CSRF-style token from <meta name="ccc-token">.
export class ApiError extends Error {
  status: number
  constructor(message: string, status: number) { super(message); this.status = status }
}

export function getToken(): string {
  try { return document.querySelector('meta[name="ccc-token"]')?.getAttribute('content') ?? '' } catch { return '' }
}

export type Params = Record<string, string | number | boolean | null | undefined | (string | number)[]>

export function qs(params?: Params): string {
  if (!params) return ''
  const u = new URLSearchParams()
  for (const [k, v] of Object.entries(params)) {
    if (v === undefined || v === null || v === '') continue
    if (Array.isArray(v)) { if (v.length) u.set(k, v.join(',')) } else u.set(k, String(v))
  }
  const s = u.toString()
  return s ? `?${s}` : ''
}

async function parse(res: Response): Promise<any> {
  const text = await res.text()
  let body: any = null
  try { body = text ? JSON.parse(text) : null } catch { /* non-JSON */ }
  if (!res.ok) {
    const msg = body?.error ?? body?.detail ?? (text && text.length < 200 ? text : `HTTP ${res.status}`)
    throw new ApiError(typeof msg === 'string' ? msg : JSON.stringify(msg), res.status)
  }
  return body
}

export async function apiGet<T = any>(path: string, params?: Params, signal?: AbortSignal): Promise<T> {
  let res: Response
  try { res = await fetch(path + qs(params), { signal, headers: { Accept: 'application/json' } }) }
  catch (e: any) { if (e?.name === 'AbortError') throw e; throw new ApiError('Cannot reach the local backend (is it running on 127.0.0.1:8765?)', 0) }
  return parse(res)
}

export async function apiSend<T = any>(method: 'POST' | 'PUT' | 'PATCH' | 'DELETE', path: string, body?: unknown): Promise<T> {
  let res: Response
  try {
    res = await fetch(path, {
      method,
      headers: { 'Content-Type': 'application/json', 'X-CCC-Token': getToken() },
      body: body === undefined ? undefined : JSON.stringify(body),
    })
  } catch { throw new ApiError('Cannot reach the local backend', 0) }
  return parse(res)
}

export const apiPost = <T = any>(path: string, body?: unknown) => apiSend<T>('POST', path, body)
export const apiPut = <T = any>(path: string, body?: unknown) => apiSend<T>('PUT', path, body)
export const apiPatch = <T = any>(path: string, body?: unknown) => apiSend<T>('PATCH', path, body)
export const apiDelete = <T = any>(path: string) => apiSend<T>('DELETE', path)

// ---------- Types (only fields the UI relies on; everything else stays loosely typed) ----------
export type Num = number | null

export interface Gpu {
  name: string; vendor: string; driver: string | null; slot: string; status: 'ok' | 'partial' | 'unavailable' | string; note: string | null; source: string | null
  utilization: Num; mem_util: Num; vram_used: Num; vram_total: Num; vram_free: Num; temp_c: Num; power_w: Num; power_limit_w: Num
  clock_mhz: Num; max_clock_mhz: Num; mem_clock_mhz: Num; pstate: string | null; fan_pct: Num; runtime_pm?: string | null
}
export interface NetIf { name: string; up: boolean; speed_mbps: Num; mtu: Num; rx_bps: Num; tx_bps: Num; rx_total: Num; tx_total: Num; errors: Num; drops: Num; kind: 'physical' | 'virtual' | 'loopback' | string }
export interface DiskDev { device: string; read_bps: Num; write_bps: Num; busy_pct: Num; read_total: Num; write_total: Num }
export interface SysLatest {
  ts: number
  cpu: { total: Num; per_core: number[]; user: Num; system: Num; idle: Num; iowait: Num; nice: Num; steal: Num; freq_mhz: Num; load: Num[] | null; temp_c: Num
    throttle: { core_events: Num; package_events: Num; core_per_s: Num; package_per_s: Num; throttling: boolean } | null }
  temps: { chip: string; label: string; current: Num; high: Num; critical: Num }[]
  mem: { total: Num; available: Num; used: Num; free: Num; cached: Num; buffers: Num; shared: Num; buff_cache: Num; percent: Num; swap_total: Num; swap_used: Num; swap_free: Num; swap_percent: Num }
  pressure: Record<string, Num> | null
  net: { rx_bps: Num; tx_bps: Num; interfaces: NetIf[] }
  disk_io: { read_bps: Num; write_bps: Num; devices: DiskDev[] }
  gpu: { devices: Gpu[]; processes: any[] }
  battery: any
  thermal?: any
  uptime_s: Num
}
export interface Mount { device: string; mountpoint: string; fstype: string; readonly: boolean; removable: boolean; loop: boolean; disk: string | null; total: Num; used: Num; free: Num; percent: Num; status: string; note: string | null }
export interface PhysDev { name: string; size: Num; model: string | null; vendor: string | null; removable: boolean; rotational: boolean; transport: string; partitions: string[]; loop: boolean; health: string | null; health_note: string | null }
export interface SysSnapshot { latest: SysLatest; storage: { mounts: Mount[]; devices: PhysDev[]; ts: number }; info: any; health: any }
export interface Proc {
  pid: number; ppid: number; name: string; user: string | null; status: string; cpu: Num; cpu_norm: Num; rss: Num; mem_pct: Num; threads: Num
  started: Num; running_s: Num; command: string | null; category: string | null; category_label: string | null; claude_session: string | null
  io_read_bps: Num; io_write_bps: Num; gpu_mem: Num
}
