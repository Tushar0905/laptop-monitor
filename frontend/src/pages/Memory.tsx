import { useSystem, LiveGuard } from '../sys'
import { useApi } from '../hooks'
import { Card } from '../components/Card'
import { Stat } from '../components/Stat'
import { Bar } from '../components/Gauge'
import { KV, PageHeader } from '../components/Misc'
import { V } from '../components/NA'
import { LiveChart } from '../components/LiveChart'
import { ChartFrame, TimeChart, xFmtFor } from '../components/ChartFrame'
import { C } from '../colors'
import { fmtBytes, fmtPct } from '../format'

export default function Memory() {
  const sys = useSystem()
  const m = sys.latest?.mem
  const p = sys.latest?.pressure
  const hist = useApi<any>('/api/system/history', { metrics: 'mem_pct,swap_pct', from: String(Math.floor(Date.now() / 6e4) * 6e4 - 24 * 3600e3) }, { refreshMs: 60000 })
  return (
    <div>
      <PageHeader title="Memory" sub="Used = total − available. Linux keeps “free” memory low on purpose: cache is reclaimable, so Available is the number that matters." />
      <LiveGuard stale={sys.stale}>
        <div className="card border-accent/30 bg-accent/5 px-3.5 py-2 mb-3 text-xs" role="note"><b>Available vs Free.</b> <b>Available</b> ({m ? fmtBytes(m.available) : '—'}) is what applications can obtain without swapping — free plus reclaimable cache. <b>Free</b> ({m ? fmtBytes(m.free) : '—'}) is memory holding nothing at all. A small “free” value is normal; a small “available” value means real pressure.</div>
        <div className="grid grid-cols-2 lg:grid-cols-6 gap-3 mb-3">
          <Stat label="Total" value={<V v={m?.total} f={fmtBytes} />} accent={C.mem} />
          <Stat label="Used" value={<V v={m?.used} f={fmtBytes} />} sub={m ? `${fmtPct(m.percent)} (total − available)` : undefined} accent={C.mem} />
          <Stat label="Available" value={<V v={m?.available} f={fmtBytes} />} accent={C.ok} />
          <Stat label="Free" value={<V v={m?.free} f={fmtBytes} />} accent={C.mem} />
          <Stat label="Buff / cache" value={<V v={m?.buff_cache} f={fmtBytes} />} accent={C.mem} />
          <Stat label="Shared" value={<V v={m?.shared} f={fmtBytes} />} accent={C.mem} />
        </div>
        <div className="grid gap-3 lg:grid-cols-3 mb-3">
          <Card title="RAM"><Bar pct={m?.percent} height={10} /><div className="text-2xs text-muted mt-1 num">{m ? `${fmtBytes(m.used)} used of ${fmtBytes(m.total)}` : '—'}</div></Card>
          <Card title="Swap (separate from RAM)"><Bar pct={m?.swap_percent} height={10} /><div className="text-2xs text-muted mt-1 num">{m ? `${fmtBytes(m.swap_used)} used of ${fmtBytes(m.swap_total)} · ${fmtBytes(m.swap_free)} free · ${fmtPct(m.swap_percent)}` : '—'}</div></Card>
          <Card title="Pressure (PSI, avg10)" info="Share of the last 10 s in which tasks stalled waiting for the resource. some = at least one task stalled; full = all tasks stalled.">
            {p ? (<><KV k="Memory some / full" v={`${p.memory_some_avg10 ?? 'N/A'} / ${p.memory_full_avg10 ?? 'N/A'} %`} /><KV k="CPU some" v={p.cpu_some_avg10 != null ? `${p.cpu_some_avg10} %` : null} /><KV k="I/O some / full" v={`${p.io_some_avg10 ?? 'N/A'} / ${p.io_full_avg10 ?? 'N/A'} %`} /></>) : <V v={null} note="PSI (/proc/pressure) not available on this kernel." />}
          </Card>
        </div>
        <div className="grid gap-3 xl:grid-cols-2">
          <LiveChart title="Live memory & swap" kind="line" yFmt={(v) => v + '%'} yDomain={[0, 105]} series={[{ key: 'mem_pct', label: 'RAM used', color: C.mem, fmt: (v) => fmtPct(v) }, { key: 'swap_pct', label: 'Swap used', color: C.swap, dashed: true, fmt: (v) => fmtPct(v) }]} />
          <ChartFrame title="Last 24 hours" loading={hist.data === undefined && !hist.error} error={hist.error}>
            <TimeChart data={hist.data?.series ?? []} kind="line" yDomain={[0, 105]} yFmt={(v) => v + '%'} xFmt={xFmtFor(24 * 3600e3)} series={[{ key: 'mem_pct', label: 'RAM used', color: C.mem, fmt: (v) => fmtPct(v) }, { key: 'swap_pct', label: 'Swap used', color: C.swap, dashed: true, fmt: (v) => fmtPct(v) }]} />
          </ChartFrame>
        </div>
      </LiveGuard>
    </div>
  )
}
