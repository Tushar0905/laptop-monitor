import { useMemo, useState } from 'react'
import { useRing } from '../live'
import { ChartFrame, TimeChart, withGaps, xFmtFor, type Series } from './ChartFrame'
import { Segmented } from './Misc'

const WINDOWS = [{ value: '60', label: '60 s' }, { value: '300', label: '5 min' }, { value: '900', label: '15 min' }]

/** Live chart fed by the shared ring buffer; gaps (nulls / missing seconds) break the line. */
export function LiveChart({ title, sub, series, yFmt, yDomain, kind = 'area', height = 190, thresholds, defaultWindow = '300', stacked }: {
  title: string; sub?: string; series: Series[]; yFmt: (v: number) => string; yDomain?: [number | 'auto', number | 'auto']; kind?: 'area' | 'line'; height?: number
  thresholds?: { y: number; label?: string }[]; defaultWindow?: string; stacked?: boolean
}) {
  const [win, setWin] = useState(defaultWindow)
  const ring = useRing(Number(win))
  const data = useMemo(() => withGaps(ring as any, 3500), [ring])
  return (
    <ChartFrame title={title} sub={sub} right={<Segmented value={win} onChange={setWin} options={WINDOWS} label="Window" />}>
      <TimeChart data={data as any} series={series} kind={kind} stacked={stacked} height={height} yFmt={yFmt} yDomain={yDomain} xFmt={xFmtFor(Number(win) * 1000)} thresholds={thresholds} />
    </ChartFrame>
  )
}
