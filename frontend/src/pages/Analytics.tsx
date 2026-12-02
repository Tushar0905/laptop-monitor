import { useMemo, useState } from 'react'
import { useApi, useMinute, useUrlState } from '../hooks'
import { useFilters, filtersToParams } from '../filters'
import { qs } from '../api'
import { Card } from '../components/Card'
import { Stat } from '../components/Stat'
import { SourceBadges } from '../components/Badge'
import { DataTable } from '../components/DataTable'
import { PageHeader, Segmented, ExportButtons } from '../components/Misc'
import { NA } from '../components/NA'
import { Async, EmptyState } from '../components/States'
import { ChartFrame, TimeChart, xFmtFor, type Series } from '../components/ChartFrame'
import { Download } from 'lucide-react'
import { C, modelColor } from '../colors'
import { fmtRateShort, ratio, fmtBytes, fmtDay, fmtDayHour, fmtNum, fmtPct, fmtRate, fmtTime, fmtUsd, fmtInt } from '../format'
import { cacheHit, COST_LABEL } from './aiBlocks'
import { pivotSeries, totalsByTime } from '../ai'

const RANGES: Record<string, number> = { '1h': 3600e3, '6h': 6 * 3600e3, '24h': 24 * 3600e3, '7d': 7 * 864e5, '30d': 30 * 864e5 }
type M = { key: string; label: string; fmt: (v: number) => string; unit?: string }
const fmtT = (v: number) => v.toFixed(0) + '°C'
const METRICS: M[] = [
  { key: 'cpu', label: 'CPU', fmt: (v) => fmtPct(v) }, { key: 'mem_pct', label: 'Memory', fmt: (v) => fmtPct(v) }, { key: 'swap_pct', label: 'Swap', fmt: (v) => fmtPct(v) },
  { key: 'cpu_temp', label: 'CPU temp', fmt: fmtT }, { key: 'gpu_util', label: 'GPU util', fmt: (v) => fmtPct(v) }, { key: 'gpu_mem_pct', label: 'GPU mem', fmt: (v) => fmtPct(v) },
  { key: 'net_rx', label: 'Net down', fmt: fmtRate }, { key: 'net_tx', label: 'Net up', fmt: fmtRate }, { key: 'disk_read', label: 'Disk read', fmt: fmtRate }, { key: 'disk_write', label: 'Disk write', fmt: fmtRate }, { key: 'load1', label: 'Load 1m', fmt: (v) => v.toFixed(2) },
  { key: 'cpu_core_max', label: 'Hottest core', fmt: fmtT }, { key: 'pch_temp', label: 'PCH temp', fmt: fmtT }, { key: 'throttle_pct', label: 'Throttled %', fmt: (v) => fmtPct(v) },
]
const GROUPS: { title: string; keys: string[]; colors: string[]; y: (v: number) => string; domain?: [number, number] }[] = [
  { title: 'CPU, memory & swap', keys: ['cpu', 'mem_pct', 'swap_pct'], colors: [C.cpu, C.mem, C.swap], y: (v) => v + '%', domain: [0, 105] },
  { title: 'CPU temperature', keys: ['cpu_temp'], colors: [C.temp], y: (v) => v + '°C' },
  { title: 'GPU', keys: ['gpu_util', 'gpu_mem_pct'], colors: [C.gpu, C.swap], y: (v) => v + '%', domain: [0, 100] },
  { title: 'Network', keys: ['net_rx', 'net_tx'], colors: [C.rx, C.tx], y: fmtRateShort },
  { title: 'Disk I/O', keys: ['disk_read', 'disk_write'], colors: [C.diskR, C.diskW], y: fmtRateShort },
  { title: 'Thermals', keys: ['cpu_temp', 'cpu_core_max', 'pch_temp'], colors: [C.cpu, '#f472b6', '#a78bfa'], y: (v) => v + '°C' },
  { title: 'Thermal throttling (% of time)', keys: ['throttle_pct'], colors: [C.warn], y: (v) => v + '%', domain: [0, 100] },
  { title: 'Load average (1 min)', keys: ['load1'], colors: [C.load], y: (v) => v.toFixed(0) },
]
const toLocalInput = (ms: number) => { const d = new Date(ms - new Date(ms).getTimezoneOffset() * 6e4); return d.toISOString().slice(0, 16) }

export default function Analytics() {
  const [range, setRange] = useUrlState('arange', '24h')
  const [cf, setCf] = useUrlState('afrom', toLocalInput(Date.now() - 864e5))
  const [ct, setCt] = useUrlState('ato', toLocalInput(Date.now()))
  const gf = useFilters()
  const [bucket, setBucket] = useState<'hour' | 'day' | 'week' | 'month'>('day')
  const minute = useMinute()
  const now = minute * 60000
  const [from, to] = range === 'custom' ? [new Date(cf).getTime(), new Date(ct).getTime()] : [now - RANGES[range], now]
  const valid = Number.isFinite(from) && Number.isFinite(to) && from < to
  const span = to - from
  const hist = useApi<any>(valid ? '/api/system/history' : null, { metrics: METRICS.map((m) => m.key).join(','), from: String(from), to: range === 'custom' ? String(to) : undefined }, { refreshMs: range === 'custom' ? 0 : 30000 })
  const gp = filtersToParams(gf.filters, now)
  const ai = { from: String(from), to: range === 'custom' ? String(to) : undefined, provider: gp.provider, models: gp.models, project: gp.project }
  const an = useApi<any>(valid ? '/api/analytics' : null, ai, { onUsage: true })
  const ts = useApi<any>(valid ? '/api/timeseries' : null, { ...ai, bucket, group: 'model', metric: 'tokens' }, { onUsage: true })
  const ov = useApi<any>(valid ? '/api/overview' : null, ai, { onUsage: true })
  const models = useApi<any[]>(valid ? '/api/models' : null, ai, { onUsage: true })
  const ph = useApi<any>(valid ? '/api/system/process-history' : null, { hours: Math.max(1, Math.ceil(span / 3600e3)), from: String(from), to: String(to) }, { refreshMs: 60000 })
  const { rows: mrows, keys } = useMemo(() => pivotSeries(ts.data?.series ?? []), [ts.data])
  const costRows = useMemo(() => totalsByTime(ts.data?.series ?? []), [ts.data])
  const all = keys.map((k) => k.key)
  const stats = hist.data?.stats ?? {}
  const sx = xFmtFor(span)
  const bx = bucket === 'hour' ? fmtDayHour : fmtDay
  const hit = cacheHit(ov.data?.totals)
  return (
    <div>
      <PageHeader title="Analytics" sub="Historical laptop metrics and AI usage for the chosen range. Gaps mean no sample (e.g. dashboard not running)."
        right={<><Segmented value={range} onChange={setRange} label="Range" options={[...Object.keys(RANGES), 'custom'].map((r) => ({ value: r, label: r }))} />
          {range === 'custom' && <><input type="datetime-local" className="input" aria-label="From" value={cf} onChange={(e) => setCf(e.target.value)} /><input type="datetime-local" className="input" aria-label="To" value={ct} onChange={(e) => setCt(e.target.value)} /></>}</>} />
      {!valid ? <Card><EmptyState title="Invalid custom range" hint="“From” must be before “To”." /></Card> : (<>
        <h2 className="text-2xs uppercase tracking-wider text-muted mb-1.5">Laptop {hist.data && <span className="normal-case text-faint">· source {hist.data.source}, resolution {fmtNum((hist.data.resolution_ms ?? 0) / 1000)} s</span>}</h2>
        <Async q={hist} rows={3}>{(h) => (<>
          <div className="grid grid-cols-2 md:grid-cols-4 xl:grid-cols-6 gap-3 mb-3">
            {METRICS.map((m) => { const s = stats[m.key]; const ok = s && s.max != null; return (
              <Stat key={m.key} label={`Avg ${m.label}`} value={ok ? m.fmt(s.avg) : <NA note="No samples for this metric in the range (sensor/driver not available)." />} sub={ok ? <>min {m.fmt(s.min)} · max {m.fmt(s.max)}<br />peak {fmtTime(s.peak_t, { hour: '2-digit', minute: '2-digit', day: 'numeric', month: 'short' })}</> : undefined} info="Average over the range" />) })}
          </div>
          <div className="grid gap-3 xl:grid-cols-2 mb-3">
            {GROUPS.map((g) => { const series: Series[] = g.keys.map((k, i) => { const m = METRICS.find((x) => x.key === k)!; return { key: k, label: m.label, color: g.colors[i], fmt: m.fmt, dashed: k === 'swap_pct' } })
              return <ChartFrame key={g.title} title={g.title}><TimeChart data={h.series} series={series} kind="line" height={170} xFmt={sx} yFmt={g.y} yDomain={g.domain} /></ChartFrame> })}
          </div>
        </>)}</Async>
        <div className="grid gap-3 xl:grid-cols-2 mb-3">
          <Card title="Top processes over the range" sub="Per-minute top-10 snapshots; processes under 0.5% CPU and 200 MB are not tracked" pad={false}>
            <Async q={ph} rows={2} h={60}>{(p) => <DataTable dense maxHeight={300} rows={p.top} rowKey={(r: any) => r.name} defaultSort={{ key: 'cpu', dir: 'desc' }} columns={[
              { key: 'n', header: 'Process', sort: (r: any) => r.name, render: (r: any) => r.name }, { key: 'c', header: 'Category', render: (r: any) => r.category ?? '—' },
              { key: 'cpu', header: 'Avg CPU*', align: 'right', info: 'Average when seen, per core (can exceed 100%).', sort: (r: any) => r.cpu_avg_when_seen, render: (r: any) => fmtPct(r.cpu_avg_when_seen) },
              { key: 'pk', header: 'Peak CPU', align: 'right', sort: (r: any) => r.cpu_peak, render: (r: any) => fmtPct(r.cpu_peak) },
              { key: 'rss', header: 'Peak RAM', align: 'right', sort: (r: any) => r.rss_peak, render: (r: any) => fmtBytes(r.rss_peak) },
              { key: 'min', header: 'Minutes seen', align: 'right', sort: (r: any) => r.minutes, render: (r: any) => r.minutes }]} />}</Async>
          </Card>
          <Card title="Export">
            <div className="space-y-2 text-xs">
              <div className="text-muted">Laptop metrics (per-minute) for the selected range:</div>
              <div className="flex gap-1">{['csv', 'json'].map((f) => <a key={f} className="btn" download href={`/api/system/export${qs({ format: f, from: String(from), to: String(to) })}`}><Download size={12} />laptop metrics .{f}</a>)}</div>
              <div className="text-muted pt-1">AI usage:</div>
              <div className="flex gap-1 flex-wrap"><ExportButtons kind="events" params={{ from: String(from), to: String(to) }} /><ExportButtons kind="sessions" params={{ from: String(from), to: String(to) }} /></div>
            </div>
          </Card>
        </div>
        <h2 className="text-2xs uppercase tracking-wider text-muted mb-1.5">AI usage</h2>
        <Async q={an} rows={2}>{(a) => (
          <div className="grid grid-cols-2 lg:grid-cols-5 gap-3 mb-3">
            <Stat label="Avg daily tokens" value={fmtNum(a.avg_daily)} accent={C.claude} badges={<SourceBadges {...a.meta} />} />
            <Stat label="Avg per session" value={fmtNum(a.avg_per_session)} accent={C.claude} />
            <Stat label="Top model" value={a.most_used_model?.display_name ?? '—'} sub={a.most_used_model ? fmtNum(a.most_used_model.total) + ' tokens' : undefined} accent={C.claude} />
            <Stat label="Top project" value={a.top_project?.name ?? '—'} sub={a.top_project ? fmtNum(a.top_project.total) + ' tokens' : undefined} accent={C.claude} />
            <Stat label="Growth vs previous range" value={a.growth_pct == null ? <NA note="No usage in the previous equal-length range to compare with." /> : `${a.growth_pct > 0 ? '+' : ''}${a.growth_pct}%`} accent={C.claude} />
            <Stat label="Projected month tokens" value={fmtNum(a.projected_month?.tokens)} sub={`${fmtUsd(a.projected_month?.cost_usd)} · ${a.projected_month?.accuracy}`} info={a.projected_month?.method} accent={C.claude} className="lg:col-span-2" />
            <Stat label="Cache hit ratio" value={fmtPct(hit == null ? null : hit * 100)} sub="cache_read ÷ (in + cache_read + cache_write)" accent={C.claude} />
          </div>)}</Async>
        <div className="grid gap-3 xl:grid-cols-2">
          <ChartFrame title="Tokens by model" right={<Segmented value={bucket} onChange={setBucket} label="Bucket" options={[{ value: 'hour', label: 'Hour' }, { value: 'day', label: 'Day' }, { value: 'week', label: 'Week' }, { value: 'month', label: 'Month' }]} />} loading={ts.data === undefined && !ts.error} error={ts.error}>
            <TimeChart data={mrows} kind="bar" stacked xKind="category" xFmt={bx} yFmt={fmtNum} series={keys.map((k) => ({ key: k.key, label: k.label, color: modelColor(k.key, all), fmt: fmtNum }))} />
          </ChartFrame>
          <ChartFrame title="Cost trend" sub={COST_LABEL} loading={ts.data === undefined && !ts.error} error={ts.error}>
            <TimeChart data={costRows} kind="bar" xKind="category" xFmt={bx} yFmt={(v) => '$' + fmtNum(v)} legend={false} series={[{ key: 'cost_usd', label: 'Est. cost', color: C.claude, fmt: fmtUsd }]} />
          </ChartFrame>
          <Card title="Model comparison" sub="Cache efficiency per model" className="xl:col-span-2" pad={false}>
            <Async q={models} rows={2} h={60}>{(m) => <DataTable dense rows={m} rowKey={(r: any) => r.model} defaultSort={{ key: 't', dir: 'desc' }} columns={[
              { key: 'n', header: 'Model', render: (r: any) => r.display_name, sort: (r: any) => r.display_name },
              { key: 't', header: 'Tokens', align: 'right', sort: (r: any) => r.total, render: (r: any) => fmtNum(r.total) },
              { key: 'req', header: 'Requests', align: 'right', sort: (r: any) => r.requests, render: (r: any) => fmtInt(r.requests) },
              { key: 'avg', header: 'Avg tok/request', align: 'right', sort: (r: any) => r.avg_tokens_per_request, render: (r: any) => fmtNum(r.avg_tokens_per_request) },
              { key: 'hit', header: 'Cache hit', align: 'right', sort: (r: any) => cacheHit({ ...r, cache_write: r.cache_write_5m + r.cache_write_1h + r.cache_write_other }) ?? -1, render: (r: any) => { const h = cacheHit({ ...r, cache_write: r.cache_write_5m + r.cache_write_1h + r.cache_write_other }); return h == null ? <NA /> : fmtPct(h * 100) } },
              { key: 'c', header: 'Est. cost', align: 'right', sort: (r: any) => r.cost_usd, render: (r: any) => fmtUsd(r.cost_usd) },
              { key: 'cpr', header: 'Cost / request', align: 'right', sort: (r: any) => ratio(r.cost_usd, r.requests), render: (r: any) => { const v = ratio(r.cost_usd, r.requests); return v == null ? <NA /> : fmtUsd(v) } }]} />}</Async>
          </Card>
        </div>
      </>)}
    </div>
  )
}
