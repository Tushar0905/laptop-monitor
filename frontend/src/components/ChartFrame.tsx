import type { ReactNode } from 'react'
import { Area, AreaChart, Bar, BarChart, CartesianGrid, Line, LineChart, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { Card } from './Card'
import { EmptyState, ErrorState, LoadingBlock } from './States'
import { fmtDay, fmtDayHour, fmtHM, fmtClock } from '../format'

export interface Series { key: string; label: string; color: string; fmt?: (v: number) => string; dashed?: boolean }
export type Row = { t: number | string; [k: string]: number | string | null | undefined }

/** Insert a null row where consecutive samples are further apart than `gapMs`, so lines break instead of bridging outages. */
export function withGaps<T extends { t: number }>(rows: T[], gapMs: number): (T | { t: number })[] {
  const out: (T | { t: number })[] = []
  rows.forEach((r, i) => {
    if (i > 0 && r.t - rows[i - 1].t > gapMs) out.push({ t: rows[i - 1].t + Math.round(gapMs / 2) })
    out.push(r)
  })
  return out
}

export const xFmtFor = (spanMs: number) => (spanMs <= 3600_000 * 1.5 ? (t: number) => fmtClock(t) : spanMs <= 3 * 86400_000 ? fmtHM : spanMs <= 8 * 86400_000 ? fmtDayHour : fmtDay)

function ChartTip({ active, payload, label, series, xFmt }: any) {
  if (!active || !payload?.length) return null
  const byKey = new Map<string, Series>(series.map((s: Series) => [s.key, s]))
  const shown = payload.filter((p: any) => byKey.has(p.dataKey))
  return (
    <div className="rounded-md border border-line bg-panel2 px-2.5 py-1.5 text-2xs shadow-xl">
      <div className="text-muted mb-1">{typeof label === 'number' ? new Date(label).toLocaleString() : xFmt ? xFmt(label) : label}</div>
      {shown.map((p: any) => {
        const s = byKey.get(p.dataKey)!
        return (
          <div key={p.dataKey} className="flex items-center gap-1.5">
            <span className="inline-block h-2 w-2 rounded-sm" style={{ background: s.color }} />
            <span className="text-muted">{s.label}</span>
            <span className="ml-auto pl-3 num font-medium">{p.value == null ? 'N/A' : (s.fmt ?? String)(p.value)}</span>
          </div>
        )
      })}
    </div>
  )
}

export function Legend({ series }: { series: Series[] }) {
  return (
    <div className="flex flex-wrap gap-x-3 gap-y-0.5 text-2xs text-muted mb-1">
      {series.map((s) => <span key={s.key} className="inline-flex items-center gap-1"><span className="h-2 w-2 rounded-sm" style={{ background: s.color }} />{s.label}</span>)}
    </div>
  )
}

export function TimeChart({ data, series, kind = 'area', stacked = false, height = 200, xFmt, yFmt = (v) => String(v), yDomain, thresholds, xKind = 'time', yWidth = 54, legend = true }: {
  data: Row[]; series: Series[]; kind?: 'area' | 'line' | 'bar'; stacked?: boolean; height?: number; xFmt?: (t: number) => string
  yFmt?: (v: number) => string; yDomain?: [number | 'auto' | 'dataMin' | 'dataMax', number | 'auto' | 'dataMin' | 'dataMax']; thresholds?: { y: number; label?: string; color?: string }[]
  xKind?: 'time' | 'category'; yWidth?: number; legend?: boolean
}) {
  const hasData = data.some((r) => series.some((s) => typeof r[s.key] === 'number'))
  if (!hasData) return <EmptyState title="No data in this range" />
  const numericX = xKind === 'time' && kind !== 'bar'
  const common = { data, margin: { top: 6, right: 8, left: 0, bottom: 0 } }
  const axes = (
    <>
      <CartesianGrid vertical={false} strokeDasharray="3 3" />
      <XAxis dataKey="t" {...(numericX ? { type: 'number' as const, scale: 'time' as const, domain: ['dataMin', 'dataMax'] as any } : {})} tickFormatter={(v) => (xFmt ? xFmt(Number(v)) : String(v))} minTickGap={36} tickLine={false} />
      <YAxis width={yWidth} tickFormatter={yFmt} tickLine={false} axisLine={false} domain={yDomain as any} />
      <Tooltip content={<ChartTip series={series} xFmt={xFmt} />} cursor={{ stroke: 'rgb(var(--muted))', strokeOpacity: 0.4 }} isAnimationActive={false} />
      {thresholds?.map((t, i) => <ReferenceLine key={i} y={t.y} stroke={t.color ?? '#f87171'} strokeDasharray="4 4" strokeOpacity={0.7} label={{ value: t.label, fill: 'rgb(var(--muted))', fontSize: 10, position: 'insideTopRight' }} />)}
    </>
  )
  return (
    <div>
      {legend && series.length > 1 && <Legend series={series} />}
      <div style={{ height }}>
        <ResponsiveContainer width="100%" height="100%">
          {kind === 'bar' ? (
            <BarChart {...common}>{axes}{series.map((s) => <Bar key={s.key} dataKey={s.key} name={s.label} fill={s.color} stackId={stacked ? 'a' : undefined} isAnimationActive={false} maxBarSize={36} />)}</BarChart>
          ) : kind === 'line' ? (
            <LineChart {...common}>{axes}{series.map((s) => <Line key={s.key} dataKey={s.key} name={s.label} stroke={s.color} strokeWidth={1.6} dot={false} connectNulls={false} strokeDasharray={s.dashed ? '4 3' : undefined} isAnimationActive={false} />)}</LineChart>
          ) : (
            <AreaChart {...common}>{axes}{series.map((s) => <Area key={s.key} dataKey={s.key} name={s.label} stroke={s.color} fill={s.color} fillOpacity={stacked ? 0.55 : 0.16} strokeWidth={1.5} stackId={stacked ? 'a' : undefined} dot={false} connectNulls={false} isAnimationActive={false} type="monotone" />)}</AreaChart>
          )}
        </ResponsiveContainer>
      </div>
    </div>
  )
}

/** Card wrapper with loading / error / empty handling for a chart. */
export function ChartFrame({ title, sub, right, loading, error, onRetry, children, className = '', info }: {
  title: ReactNode; sub?: ReactNode; right?: ReactNode; loading?: boolean; error?: Error | null; onRetry?: () => void; children: ReactNode; className?: string; info?: ReactNode
}) {
  return (
    <Card title={title} sub={sub} right={right} className={className} info={info}>
      {error && !loading ? <ErrorState error={error} onRetry={onRetry} /> : loading ? <LoadingBlock h={150} rows={2} /> : children}
    </Card>
  )
}
