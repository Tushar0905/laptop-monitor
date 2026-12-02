import { staleness, STALE_MS } from '../stale'
import { mergeRing, pointFromSnapshot } from '../live'
import latest from '../__fixtures__/SYNTHETIC_sample_system_latest.json'

describe('stale detection', () => {
  const now = 100_000
  it('is fresh when connected and recent', () => {
    expect(staleness({ conn: 'connected', lastSystemAt: now - 1000, now }).stale).toBe(false)
  })
  it('is stale after more than 5 s without a system event', () => {
    const s = staleness({ conn: 'connected', lastSystemAt: now - (STALE_MS + 1), now })
    expect(s.stale).toBe(true); expect(s.reason).toBe('silent')
    expect(staleness({ conn: 'connected', lastSystemAt: now - STALE_MS, now }).stale).toBe(false)
  })
  it('is stale whenever the stream is down', () => {
    expect(staleness({ conn: 'reconnecting', lastSystemAt: now, now }).reason).toBe('stream-down')
    expect(staleness({ conn: 'offline', lastSystemAt: null, now }).stale).toBe(true)
  })
  it('is not stale while first connecting, stale if connected but never received data', () => {
    expect(staleness({ conn: 'connecting', lastSystemAt: null, now }).stale).toBe(false)
    expect(staleness({ conn: 'connected', lastSystemAt: null, now }).reason).toBe('no-data')
  })
})

describe('ring buffer', () => {
  it('maps snapshots to points with null GPU (no fake zeros)', () => {
    const p = pointFromSnapshot(latest as any)
    expect(p.cpu).toBe(29.4); expect(p.gpu_util).toBeNull(); expect(p.mem_pct).toBeCloseTo(90.96)
  })
  it('dedupes, sorts and caps', () => {
    const r = mergeRing([{ t: 3 }, { t: 1 }], [{ t: 2 }, { t: 3, x: 1 }], 3)
    expect(r.map((x) => x.t)).toEqual([1, 2, 3])
    expect(mergeRing(r, [{ t: 4 }], 3).map((x) => x.t)).toEqual([2, 3, 4])
  })
})
