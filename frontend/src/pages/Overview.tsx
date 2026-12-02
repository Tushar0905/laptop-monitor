import { Link } from 'react-router-dom'
import { useMemo, type ReactNode } from 'react'
import { useAiQuery, totalsByTime } from '../ai'
import { useApi, useMinute } from '../hooks'
import { useLive, useRing, useStale } from '../live'
import { useSystem, LiveGuard } from '../sys'
import { Card } from '../components/Card'
import { Stat } from '../components/Stat'
import { Badge } from '../components/Badge'
import { Spark } from '../components/Spark'
import { Async, EmptyState } from '../components/States'
import { ChartFrame, TimeChart, withGaps, xFmtFor } from '../components/ChartFrame'
import { NA } from '../components/NA'
import { PageHeader } from '../components/Misc'
import { C, tempColor } from '../colors'
import { fmtInt, fmtUsd, fmtAgo, fmtBytes, fmtDay, fmtNum, fmtPct, fmtRate, fmtDuration } from '../format'
import { ModelDonut } from './aiBlocks'
import { LimitWindow } from './Limits'
import { EventFeed, statusTone } from './Live'
import { sevTone } from './Alerts'

function MiniLive({ title, to, value, sub, data, color, max }: { title: string; to: string; value: ReactNode; sub?: ReactNode; data: (number | null)[]; color: string; max?: number }) {
  return (
    <Link to={to} className="block"><Stat label={title} value={value} sub={<>{sub}<span className="block mt-1 2xl:hidden"><Spark values={data} color={color} min={0} max={max} w={140} h={18} /></span></>} accent={color} right={<span className="shrink-0 hidden 2xl:block"><Spark values={data} color={color} min={0} max={max} w={70} h={22} /></span>} className="hover:border-muted/50 transition-colors" /></Link>
  )
}

export default function Overview() {
  const { q: ov } = useAiQuery('/api/overview', undefined, 'combined')
  const { q: prov } = useAiQuery('/api/providers', undefined, 'combined')
  const minute = useMinute()
  const ts = useApi<any>('/api/timeseries', { bucket: 'day', group: 'none', metric: 'tokens', from: String(minute * 60000 - 7 * 864e5) }, { onUsage: true })
  const live = useApi<any>('/api/live', undefined, { onUsage: true, onLive: true })
  const alerts = useApi<any[]>('/api/alerts', { status: 'active' }, { onAlert: true, refreshMs: 30000 })
  const sys = useSystem()
  const ring = useRing(900)
  const procs = useLive((s) => s.procs)
  const st = useStale()
  const L = sys.latest
  const spark = (k: string) => ring.slice(-60).map((p) => p[k] as number | null)
  const claude = prov.data?.providers?.claude?.totals, fable = prov.data?.providers?.fable?.totals
  const rows = useMemo(() => totalsByTime(ts.data?.series ?? []), [ts.data])
  const trend = useMemo(() => withGaps(ring as any, 4000), [ring])
  const root = sys.storage?.mounts?.find((m) => m.mountpoint === '/')
  const gpu = L?.gpu?.devices?.find((d) => d.utilization != null)
  const net = L?.net
  return (
    <div>
      <PageHeader title="Overview" sub="Local AI usage and laptop health at a glance." />
      <div className="card px-3.5 py-2 mb-3 flex flex-wrap gap-x-6 gap-y-1 text-xs items-center" aria-label="Health strip">
        <span>System: <b className={st.stale ? 'text-warn' : 'text-ok'}>{st.stale ? 'live data stale' : 'sampling live'}</b></span>
        <span>Last update: <b className="num">{st.lastSystemAt ? fmtAgo(st.lastSystemAt, st.now) : '—'}</b></span>
        <span>Uptime: <b className="num">{fmtDuration(L?.uptime_s)}</b></span>
        <span>Active Claude sessions: <b className="num">{ov.data?.active_sessions ?? '—'}</b></span>
      </div>

      <h2 className="text-2xs uppercase tracking-wider text-muted mb-1.5">AI</h2>
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-3 mb-3">
        <Stat label="Claude tokens" value={claude ? fmtNum(claude.total) : '—'} sub={claude ? `${fmtInt(claude.requests)} requests` : undefined} accent={C.claude} />
        <Stat label="Fable tokens" value={fable ? fmtNum(fable.total) : '—'} sub={fable && fable.total === 0 ? 'no Fable usage in range · quota not exposed' : 'quota: not exposed'} accent={C.fable} />
        <Stat label="Combined tracked tokens" value={claude && fable ? fmtNum(claude.total + fable.total) : '—'} accent={C.claude} info="Sum of token counts only; limits/quotas are % and never added." sub="token counts only" />
        <Stat label="Est. cost (Claude + Fable)" value={ov.data ? fmtUsd(ov.data.totals.cost_usd) : 'N/A'} sub="API list-price estimate" accent={C.claude} />
      </div>
      <div className="grid gap-3 lg:grid-cols-3 mb-3">
        <ModelDonut />
        <Card title="Limits summary" right={<Link className="text-2xs text-accent" to="/limits">details</Link>}>
          <Async q={ov} rows={2} h={60}>{(d) => <div className="grid gap-2">{(['five_hour', 'seven_day'] as const).map((k) => <LimitWindow key={k} compact w={{ window: k, ...d.limits_summary[k], source: 'statusline', accuracy: d.limits_summary[k].status === 'unavailable' ? 'unavailable' : d.limits_summary[k].accuracy }} />)}</div>}</Async>
        </Card>
        <Card title="Active Claude Code sessions" right={<Link className="text-2xs text-accent" to="/live">live</Link>}>
          <Async q={live} rows={2} h={60}>{(d) => d.active_sessions.length ? <ul className="text-xs space-y-1.5">{d.active_sessions.map((s: any) => <li key={s.pid} className="flex items-center gap-2"><Badge tone={statusTone(s.status)}>{s.status}</Badge><span className="truncate">{s.project_name}</span><span className="ml-auto text-faint">{fmtAgo(s.updated_at)}</span></li>)}</ul> : <EmptyState title="No active sessions" />}</Async>
        </Card>
      </div>

      <h2 className="text-2xs uppercase tracking-wider text-muted mb-1.5">Laptop</h2>
      <LiveGuard stale={st.stale}>
        <div className="grid grid-cols-2 md:grid-cols-3 xl:grid-cols-6 gap-3 mb-3">
          <MiniLive title="CPU Temp" to="/thermals" color={tempColor(L?.thermal?.cpu_package_c)} data={spark('cpu_temp')} value={L?.thermal?.cpu_package_c != null ? <span style={{ color: tempColor(L.thermal.cpu_package_c) }}>{L.thermal.cpu_package_c.toFixed(0)}°C</span> : <NA note="CPU package temperature not exposed." />} sub={L?.thermal?.throttle?.package_time_pct != null ? `throttled ${fmtPct(L.thermal.throttle.package_time_pct, 0)}` : 'throttle N/A'} />
          <MiniLive title="CPU" to="/cpu" color={C.cpu} max={100} data={spark('cpu')} value={L ? fmtPct(L.cpu.total) : '—'} sub={L?.cpu.temp_c != null ? `${L.cpu.temp_c.toFixed(0)}°C · ${L.cpu.freq_mhz ?? '—'} MHz` : 'temp N/A'} />
          <MiniLive title="RAM" to="/memory" color={C.mem} max={100} data={spark('mem_pct')} value={L ? fmtPct(L.mem.percent) : '—'} sub={L ? `${fmtBytes(L.mem.available)} available` : undefined} />
          <MiniLive title="Storage /" to="/storage" color={root && (root.percent ?? 0) >= 85 ? C.warn : C.temp} data={[]} value={root ? fmtPct(root.percent) : '—'} sub={root ? `${fmtBytes(root.free)} free` : undefined} />
          <MiniLive title="GPU" to="/gpu" color={C.gpu} max={100} data={spark('gpu_util')} value={gpu ? fmtPct(gpu.utilization) : <NA note="No GPU exposes utilization (NVIDIA driver not loaded; Intel iGPU busy% needs root)." />} sub={gpu ? gpu.name : 'metrics unavailable'} />
          <MiniLive title="Network" to="/network" color={C.rx} data={spark('net_rx')} value={net ? fmtRate(net.rx_bps) : '—'} sub={net ? `up ${fmtRate(net.tx_bps)}` : undefined} />
        </div>
      </LiveGuard>

      <div className="grid gap-3 xl:grid-cols-2">
        <Card title="Top 5 CPU processes" sub="CPU % is per core (100% = one core)" right={<Link className="text-2xs text-accent" to="/processes">all</Link>}>
          <LiveGuard stale={st.stale}>{procs?.top_cpu?.length ? <ul className="text-xs space-y-1">{procs.top_cpu.slice(0, 5).map((p: any) => <li key={p.pid} className="flex gap-2"><span className="truncate">{p.name}</span><span className="text-faint font-mono">{p.pid}</span><span className="ml-auto num">{fmtPct(p.cpu)}</span><span className="num text-muted w-16 text-right">{fmtBytes(p.rss)}</span></li>)}</ul> : <EmptyState title="Waiting for process sample" />}</LiveGuard>
        </Card>
        <Card title="Recent AI activity" right={<Link className="text-2xs text-accent" to="/live">more</Link>}>
          <Async q={live} rows={2} h={60}>{(d) => <EventFeed events={d.recent_events} limit={6} />}</Async>
        </Card>
        <ChartFrame title="Token trend (7 days)" sub="Daily total tokens, all models" loading={ts.data === undefined && !ts.error} error={ts.error}>
          <TimeChart data={rows} kind="bar" xKind="category" xFmt={fmtDay} yFmt={fmtNum} legend={false} height={160} series={[{ key: 'total', label: 'Tokens', color: C.claude, fmt: fmtNum }]} />
        </ChartFrame>
        <ChartFrame title="System trend (last 15 min)" sub="CPU % and memory % from the 1 s ring buffer">
          <LiveGuard stale={st.stale}><TimeChart data={trend as any} kind="line" xFmt={xFmtFor(900_000)} yFmt={(v) => v + '%'} yDomain={[0, 100]} height={160}
            series={[{ key: 'cpu', label: 'CPU', color: C.cpu, fmt: (v) => fmtPct(v) }, { key: 'mem_pct', label: 'Memory', color: C.mem, fmt: (v) => fmtPct(v) }]} /></LiveGuard>
        </ChartFrame>
        <Card title="Active alerts" className="xl:col-span-2" right={<Link className="text-2xs text-accent" to="/alerts">all</Link>}>
          <Async q={alerts} rows={1} h={40}>{(a) => a.length ? <ul className="text-xs space-y-1">{a.slice(0, 5).map((x) => <li key={x.id} className="flex gap-2 items-center"><Badge tone={sevTone(x.severity)}>{x.severity}</Badge><span className="truncate">{x.title}</span><span className="ml-auto text-faint whitespace-nowrap">{fmtAgo(x.created_at)}</span></li>)}</ul> : <EmptyState title="No active alerts" />}</Async>
        </Card>
      </div>
    </div>
  )
}
