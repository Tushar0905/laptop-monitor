// Reusable AI usage building blocks, driven by global filters (and optionally a forced provider).
import { Fragment, useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import { Cell, Pie, PieChart, ResponsiveContainer, Tooltip } from 'recharts'
import { useAiQuery, pivotSeries, totalsByTime } from '../ai'
import { Card } from '../components/Card'
import { ChartFrame, TimeChart, xFmtFor, type Series } from '../components/ChartFrame'
import { Segmented } from '../components/Misc'
import { EmptyState } from '../components/States'
import { Badge } from '../components/Badge'
import { C, modelColor, providerColor } from '../colors'
import { providerOf, type Provider } from '../filters'
import { fmtDay, fmtDayHour, fmtNum, fmtPct, fmtUsd, ratio } from '../format'

export const COST_LABEL = 'API list-price estimate'

export function cacheHit(t: any): number | null {
  return ratio(t?.cache_read, (t?.input ?? 0) + (t?.cache_read ?? 0) + (t?.cache_write ?? 0))
}

type Bucket = 'hour' | 'day'
export function useBucket(initial: Bucket = 'day') { return useState<Bucket>(initial) }
const BucketToggle = ({ v, set }: { v: Bucket; set: (b: Bucket) => void }) => <Segmented<Bucket> value={v} onChange={set} label="Bucket" options={[{ value: 'hour', label: 'Hourly' }, { value: 'day', label: 'Daily' }]} />
const bxf = (b: string) => (b === 'hour' ? fmtDayHour : fmtDay)

export function TokenTimeline({ forced, title = 'Token consumption over time' }: { forced?: Provider; title?: string }) {
  const [bucket, setBucket] = useBucket('day')
  const { q } = useAiQuery('/api/timeseries', { bucket, group: 'model', metric: 'tokens' }, forced)
  const { rows, keys } = useMemo(() => pivotSeries(q.data?.series ?? []), [q.data])
  const all = keys.map((k) => k.key)
  const series: Series[] = keys.map((k) => ({ key: k.key, label: k.label, color: modelColor(k.key, all), fmt: fmtNum }))
  return (
    <ChartFrame title={title} sub="Total tokens (input + output + cache read + cache write), stacked by model" right={<BucketToggle v={bucket} set={setBucket} />} loading={q.data === undefined && !q.error} error={q.error} onRetry={q.reload}>
      <TimeChart data={rows} series={series} kind={bucket === 'hour' ? 'area' : 'bar'} stacked xKind="category" xFmt={bxf(bucket)} yFmt={fmtNum} height={220} />
    </ChartFrame>
  )
}

export function ProviderSplit({ forced }: { forced?: Provider }) {
  const [bucket, setBucket] = useBucket('day')
  const { q } = useAiQuery('/api/timeseries', { bucket, group: 'model', metric: 'tokens' }, forced)
  const rows = useMemo(() => {
    const m = new Map<number, any>()
    for (const s of q.data?.series ?? []) for (const p of s.points) {
      const r = m.get(p.t) ?? { t: p.t, claude: 0, fable: 0 }
      r[providerOf(s.key)] += p.total ?? 0
      m.set(p.t, r)
    }
    return [...m.values()].sort((a, b) => a.t - b.t)
  }, [q.data])
  const series: Series[] = [{ key: 'claude', label: 'Claude', color: C.claude, fmt: fmtNum }, { key: 'fable', label: 'Fable', color: C.fable, fmt: fmtNum }]
  return (
    <ChartFrame title="Claude vs Fable" sub="Tokens per bucket. Fable = models whose id contains “fable”." right={<BucketToggle v={bucket} set={setBucket} />} loading={q.data === undefined && !q.error} error={q.error} onRetry={q.reload}>
      <TimeChart data={rows} series={series} kind={bucket === 'hour' ? 'area' : 'bar'} xKind="category" xFmt={bxf(bucket)} yFmt={fmtNum} stacked height={200} />
    </ChartFrame>
  )
}

export function TokenBreakdown({ forced }: { forced?: Provider }) {
  const { q } = useAiQuery('/api/overview', undefined, forced)
  const t = q.data?.totals
  const parts = t ? [
    { name: 'Input', v: t.input, c: C.input }, { name: 'Output', v: t.output, c: C.output },
    { name: 'Cache read', v: t.cache_read, c: C.cacheRead }, { name: 'Cache write', v: t.cache_write, c: C.cacheWrite },
  ] : []
  const sum = parts.reduce((a, p) => a + p.v, 0)
  const hit = cacheHit(t)
  return (
    <ChartFrame title="Token breakdown" sub="Input / output / cache read / cache write" loading={q.data === undefined && !q.error} error={q.error} onRetry={q.reload}>
      {!t || sum === 0 ? <EmptyState /> : (
        <div className="flex flex-wrap items-center gap-4">
          <div className="h-[140px] w-[140px] relative">
            <ResponsiveContainer><PieChart><Pie data={parts} dataKey="v" innerRadius={44} outerRadius={64} stroke="none" isAnimationActive={false}>{parts.map((p) => <Cell key={p.name} fill={p.c} />)}</Pie>
              <Tooltip formatter={(v: any, n: any) => [fmtNum(v), n]} contentStyle={{ background: 'rgb(var(--panel2))', border: '1px solid rgb(var(--line))', fontSize: 11 }} /></PieChart></ResponsiveContainer>
            <div className="absolute inset-0 grid place-items-center pointer-events-none text-center"><div><div className="text-sm font-semibold num">{fmtNum(sum)}</div><div className="text-2xs text-faint">tokens</div></div></div>
          </div>
          <ul className="text-xs space-y-1 flex-1 min-w-[160px]">
            {parts.map((p) => <li key={p.name} className="flex items-center gap-2"><span className="h-2 w-2 rounded-sm" style={{ background: p.c }} />{p.name}<span className="ml-auto num">{fmtNum(p.v)}</span><span className="num text-faint w-12 text-right">{fmtPct((p.v / sum) * 100)}</span></li>)}
            <li className="flex items-center gap-2 pt-1 border-t border-line/60"><span className="text-muted" title="cache_read ÷ (input + cache_read + cache_write)">Cache hit ratio</span><span className="ml-auto num font-medium">{fmtPct(hit == null ? null : hit * 100)}</span></li>
            <li className="flex items-center gap-2 text-2xs text-faint">Thinking tokens (included in output): {fmtNum(t.thinking)}</li>
          </ul>
        </div>
      )}
    </ChartFrame>
  )
}

export function RequestsPerModel({ forced }: { forced?: Provider }) {
  const { q } = useAiQuery('/api/models', undefined, forced)
  const rows = useMemo(() => [...(q.data ?? [])].filter((m: any) => !forced || providerOf(m.model) === forced).sort((a: any, b: any) => b.requests - a.requests), [q.data, forced])
  const max = Math.max(1, ...rows.map((r: any) => r.requests))
  return (
    <ChartFrame title="Requests per model" loading={q.data === undefined && !q.error} error={q.error} onRetry={q.reload}>
      {!rows.length ? <EmptyState /> : <ul className="space-y-1.5">{rows.map((m: any) => (
        <li key={m.model} className="text-xs"><div className="flex justify-between"><span>{m.display_name}</span><span className="num text-muted">{fmtNum(m.requests)}</span></div>
          <div className="h-1.5 rounded-full bg-line/60 mt-0.5"><div className="h-full rounded-full" style={{ width: `${(m.requests / max) * 100}%`, background: modelColor(m.model, rows.map((r: any) => r.model)) }} /></div></li>))}</ul>}
    </ChartFrame>
  )
}

export function CostTrend({ forced }: { forced?: Provider }) {
  const [bucket, setBucket] = useBucket('day')
  const { q } = useAiQuery('/api/timeseries', { bucket, group: 'none', metric: 'cost' }, forced)
  const rows = useMemo(() => totalsByTime(q.data?.series ?? []), [q.data])
  const total = rows.reduce((a, r) => a + r.cost_usd, 0)
  return (
    <ChartFrame title="Cost trend" sub={<>{COST_LABEL} — subscription usage is not billed per token. Range total {fmtUsd(total)}</>} right={<BucketToggle v={bucket} set={setBucket} />} loading={q.data === undefined && !q.error} error={q.error} onRetry={q.reload}>
      <TimeChart data={rows} series={[{ key: 'cost_usd', label: 'Est. cost (USD)', color: forced === 'fable' ? C.fable : C.claude, fmt: fmtUsd }]} kind="bar" xKind="category" xFmt={bxf(bucket)} yFmt={(v) => '$' + fmtNum(v)} height={190} />
    </ChartFrame>
  )
}

export function ProjectUsage({ forced }: { forced?: Provider }) {
  const { q } = useAiQuery('/api/projects', undefined, forced)
  const rows = (q.data ?? []).slice(0, 8)
  const max = Math.max(1, ...rows.map((r: any) => r.total))
  return (
    <ChartFrame title="Usage by project" sub="Total tokens in range (follows provider/model filters)" loading={q.data === undefined && !q.error} error={q.error} onRetry={q.reload}>
      {!rows.length ? <EmptyState /> : <ul className="space-y-1.5">{rows.map((p: any) => (
        <li key={p.id} className="text-xs"><div className="flex justify-between gap-2"><Link to={`/projects/${encodeURIComponent(p.id)}`} className="truncate hover:underline">{p.name}</Link><span className="num text-muted whitespace-nowrap">{fmtNum(p.total)} · {fmtUsd(p.cost_usd)}</span></div>
          <div className="h-1.5 rounded-full bg-line/60 mt-0.5"><div className="h-full rounded-full" style={{ width: `${(p.total / max) * 100}%`, background: providerColor(forced === 'fable' ? 'fable' : 'claude') }} /></div></li>))}</ul>}
    </ChartFrame>
  )
}

const DOW = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']
export function HourHeat({ forced }: { forced?: Provider }) {
  const { q } = useAiQuery('/api/analytics', undefined, forced)
  const heat: any[] = q.data?.heatmap ?? []
  const max = Math.max(1, ...heat.map((h) => h.total))
  const hours: any[] = q.data?.peak_hours ?? []
  const hmax = Math.max(1, ...hours.map((h) => h.total))
  return (
    <ChartFrame title="Hourly activity" sub="Tokens by weekday × hour of day (backend timezone). Follows the provider/model filters." loading={q.data === undefined && !q.error} error={q.error} onRetry={q.reload}>
      {!heat.some((h) => h.total > 0) ? <EmptyState /> : (<>
        <div className="grid gap-[2px]" style={{ gridTemplateColumns: '28px repeat(24, minmax(0, 1fr))' }} role="img" aria-label="Heatmap of token usage by weekday and hour">
          <div />{Array.from({ length: 24 }, (_, h) => <div key={h} className="text-[9px] text-faint text-center">{h % 3 === 0 ? h : ''}</div>)}
          {DOW.map((d, di) => (<Fragment key={di}>{[<div key={'l' + di} className="text-[10px] text-faint leading-4">{d}</div>,
            ...Array.from({ length: 24 }, (_, h) => { const v = heat.find((x) => x.dow === di && x.hour === h)?.total ?? 0; return <div key={`${di}-${h}`} className="h-4 rounded-[3px]" title={`${d} ${h}:00 — ${fmtNum(v)} tokens`} style={{ background: `rgb(var(--claude) / ${v ? 0.12 + 0.88 * (v / max) : 0.05})` }} /> })]}</Fragment>))}
        </div>
        <div className="mt-3 flex items-end gap-[2px] h-14" aria-label="Tokens by hour of day">{hours.map((h) => <div key={h.hour_of_day} className="flex-1 rounded-t-sm" title={`${h.hour_of_day}:00 — ${fmtNum(h.total)}`} style={{ height: `${Math.max(2, (h.total / hmax) * 100)}%`, background: C.claude, opacity: 0.8 }} />)}</div>
      </>)}
    </ChartFrame>
  )
}

export function ModelDonut({ forced }: { forced?: Provider }) {
  const { q } = useAiQuery('/api/models', undefined, forced)
  const rows: any[] = (q.data ?? []).filter((m: any) => !forced || providerOf(m.model) === forced).filter((m: any) => m.total > 0)
  const all = rows.map((r) => r.model)
  return (
    <ChartFrame title="Model distribution" sub="Share of total tokens" loading={q.data === undefined && !q.error} error={q.error} onRetry={q.reload}>
      {!rows.length ? <EmptyState /> : (
        <div className="flex items-center gap-3">
          <div className="h-[130px] w-[130px] shrink-0"><ResponsiveContainer><PieChart><Pie data={rows} dataKey="total" nameKey="display_name" innerRadius={38} outerRadius={60} stroke="none" isAnimationActive={false}>{rows.map((m) => <Cell key={m.model} fill={modelColor(m.model, all)} />)}</Pie>
            <Tooltip formatter={(v: any, n: any) => [fmtNum(v), n]} contentStyle={{ background: 'rgb(var(--panel2))', border: '1px solid rgb(var(--line))', fontSize: 11 }} /></PieChart></ResponsiveContainer></div>
          <ul className="text-xs space-y-1 min-w-0 flex-1">{rows.map((m) => <li key={m.model} className="flex items-center gap-1.5 min-w-0"><span className="h-2 w-2 rounded-sm shrink-0" style={{ background: modelColor(m.model, all) }} /><span className="truncate">{m.display_name}</span>{providerOf(m.model) === 'fable' && <Badge tone="fable">Fable</Badge>}<span className="ml-auto num text-muted">{fmtPct(m.share_pct)}</span></li>)}</ul>
        </div>
      )}
    </ChartFrame>
  )
}
export { xFmtFor }
