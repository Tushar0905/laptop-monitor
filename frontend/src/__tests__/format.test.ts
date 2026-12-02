import { fmtRateShort, fmtNum, fmtBytes, fmtRate, fmtPct, fmtUsd, fmtDuration, fmtAgo, DASH } from '../format'

describe('formatters', () => {
  it('compacts counts', () => {
    expect(fmtNum(999)).toBe('999')
    expect(fmtNum(1234)).toBe('1.2K')
    expect(fmtNum(1_234_567)).toBe('1.2M')
    expect(fmtNum(2_000_000_000)).toBe('2B')
    expect(fmtNum(null)).toBe(DASH)
    expect(fmtNum(NaN)).toBe(DASH)
  })
  it('formats bytes and rates', () => {
    expect(fmtBytes(0)).toBe('0 B')
    expect(fmtBytes(3.4 * 1024 ** 3)).toBe('3.4 GiB')
    expect(fmtBytes(512)).toBe('512 B')
    expect(fmtRate(12.5 * 1024 * 1024)).toBe('12.5 MiB/s')
    expect(fmtRate(undefined)).toBe(DASH)
  })
  it('compact rate axis labels', () => { expect(fmtRateShort(1.2 * 1024 * 1024)).toBe('1.2M/s'); expect(fmtRateShort(null)).toBe(DASH) })
  it('formats pct, usd, duration, ago', () => {
    expect(fmtPct(12.345)).toBe('12.3%')
    expect(fmtPct(null)).toBe(DASH)
    expect(fmtUsd(236.82137)).toBe('$236.82')
    expect(fmtUsd(0.0074)).toBe('$0.0074')
    expect(fmtDuration(65)).toBe('1m 5s')
    expect(fmtDuration(90061)).toBe('1d 1h')
    expect(fmtAgo(1000, 31000)).toBe('30s ago')
    expect(fmtAgo(0, 3 * 3600_000)).toBe('3h ago')
  })
})
