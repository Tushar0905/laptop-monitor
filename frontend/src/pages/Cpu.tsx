import { useMemo } from 'react'
import { Link } from 'react-router-dom'
import { useSystem, LiveGuard } from '../sys'
import { useApi } from '../hooks'
import { Card } from '../components/Card'
import { Stat } from '../components/Stat'
import { Bar } from '../components/Gauge'
import { Badge } from '../components/Badge'
import { PageHeader } from '../components/Misc'
import { V, NA } from '../components/NA'
import { LiveChart } from '../components/LiveChart'
import { ChartFrame, TimeChart, xFmtFor } from '../components/ChartFrame'
import { C, thresholdColor } from '../colors'
import { fmtPct, fmtNum } from '../format'

export default function Cpu() {
  const sys = useSystem()
  const L = sys.latest
  const c = L?.cpu
  const hist = useApi<any>('/api/system/history', { metrics: 'load1,cpu_temp', from: String(Math.floor(Date.now() / 6e4) * 6e4 - 6 * 3600e3), to: undefined }, { refreshMs: 60000 })
  const temps = useMemo(() => [...(L?.temps ?? [])].sort((a, b) => (b.current ?? -Infinity) - (a.current ?? -Infinity)), [L?.temps])
  return (
    <div>
      <PageHeader title="CPU" sub="Live 1 s samples. Missing sensors show N/A." />
      <LiveGuard stale={sys.stale}>
        <div className="grid grid-cols-2 lg:grid-cols-6 gap-3 mb-3">
          <Stat label="Total" value={<V v={c?.total} f={fmtPct} />} accent={C.cpu} />
          <Stat label="User / system" value={c ? `${fmtNum(c.user)} / ${fmtNum(c.system)}%` : '—'} accent={C.cpu} sub={c ? `nice ${fmtPct(c.nice)} · steal ${fmtPct(c.steal)}` : undefined} />
          <Stat label="I/O wait" value={<V v={c?.iowait} f={fmtPct} />} accent={C.cpu} />
          <Stat label="Frequency" value={<V v={c?.freq_mhz} f={(v) => `${v} MHz`} />} accent={C.cpu} />
          <Stat label="Load 1/5/15" value={c?.load?.[0] != null ? c.load[0].toFixed(2) : <NA />} sub={c?.load ? `5 min ${c.load[1]?.toFixed(2) ?? 'N/A'} · 15 min ${c.load[2]?.toFixed(2) ?? 'N/A'}` : undefined} accent={C.load} />
          <Stat label="Throttle events/s" value={c?.throttle ? <span className={c.throttle.throttling ? 'text-warn' : ''}>{c.throttle.core_per_s != null ? c.throttle.core_per_s.toFixed(1) : 'N/A'}</span> : <NA note="Thermal throttle counters unavailable." />} accent={C.warn}
            sub={c?.throttle ? <>package {c.throttle.package_per_s != null ? `${c.throttle.package_per_s.toFixed(1)}/s` : 'N/A'} {c.throttle.throttling && <Badge tone="warn">throttling now</Badge>}</> : undefined} />
        </div>
        <div className="grid gap-3 xl:grid-cols-2 mb-3">
          <LiveChart title="CPU usage" sub="user + system + iowait, %" yFmt={(v) => v + '%'} yDomain={[0, 100]} stacked series={[{ key: 'user', label: 'User', color: C.cpu, fmt: fmtPct }, { key: 'system', label: 'System', color: '#818cf8', fmt: fmtPct }, { key: 'iowait', label: 'I/O wait', color: C.warn, fmt: fmtPct }]} />
          <LiveChart title="CPU temperature" kind="line" yFmt={(v) => v + '°C'} thresholds={[{ y: 100, label: 'high 100°C' }]} series={[{ key: 'cpu_temp', label: 'Package temp', color: C.temp, fmt: (v) => v.toFixed(0) + '°C' }]} />
          <LiveChart title="Frequency" kind="line" yFmt={(v) => v + ''} series={[{ key: 'freq', label: 'MHz', color: C.load, fmt: (v) => v + ' MHz' }]} />
          <ChartFrame title="Load average (1 min, last 6 h)" loading={hist.data === undefined && !hist.error} error={hist.error}>
            <TimeChart data={hist.data?.series ?? []} kind="line" series={[{ key: 'load1', label: 'Load 1m', color: C.load, fmt: (v) => v.toFixed(2) }]} yFmt={(v) => v.toFixed(0)} xFmt={xFmtFor(6 * 3600e3)} legend={false} />
          </ChartFrame>
        </div>
        <div className="grid gap-3 xl:grid-cols-2">
          <Card title={`Per-core usage (${c?.per_core.length ?? 0} threads)`}>
            <div className="grid grid-cols-2 gap-x-4 gap-y-1.5">{(c?.per_core ?? []).map((v, i) => <div key={i} className="text-2xs"><div className="flex justify-between text-muted"><span>core {i}</span><span className="num">{fmtPct(v, 0)}</span></div><Bar pct={v} color={thresholdColor(v, 70, 90)} height={5} /></div>)}</div>
          </Card>
          <Card title="Temperature sensors" sub={<>Highest first · <Link to="/thermals" className="text-accent">full thermals page</Link></>}>
            {temps.length ? <ul className="text-xs space-y-1">{temps.map((t, i) => <li key={i} className="flex gap-2"><span className="text-muted">{t.chip}</span><span>{t.label}</span><span className="ml-auto num" style={{ color: (t.critical && t.current != null && t.current >= t.critical - 5) ? C.bad : undefined }}>{t.current != null ? `${t.current.toFixed(0)}°C` : <NA />}</span><span className="text-faint num w-24 text-right">{t.high != null ? `high ${t.high.toFixed(0)}` : 'high N/A'}</span></li>)}</ul> : <NA note="No temperature sensors exposed." />}
          </Card>
        </div>
      </LiveGuard>
    </div>
  )
}
