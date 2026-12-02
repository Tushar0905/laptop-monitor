// Tiny SVG sparkline; null values break the line (gaps, never fake zeros).
export function Spark({ values, color = 'rgb(var(--cool))', w = 110, h = 28, min, max, fill = true }: {
  values: (number | null | undefined)[]; color?: string; w?: number; h?: number; min?: number; max?: number; fill?: boolean
}) {
  const nums = values.filter((v): v is number => typeof v === 'number' && Number.isFinite(v))
  if (nums.length < 2) return <svg width={w} height={h} aria-hidden><line x1="0" x2={w} y1={h - 1} y2={h - 1} stroke="rgb(var(--line))" strokeDasharray="3 3" /></svg>
  const lo = min ?? Math.min(...nums), hi = max ?? Math.max(...nums), span = hi - lo || 1
  const n = values.length
  const X = (i: number) => (i / (n - 1)) * (w - 2) + 1
  const Y = (v: number) => h - 2 - ((v - lo) / span) * (h - 4)
  const segs: string[] = []
  let cur: [number, number][] = []
  const flush = () => { if (cur.length > 1) segs.push(cur.map(([x, y], i) => `${i ? 'L' : 'M'}${x.toFixed(1)},${y.toFixed(1)}`).join('')); cur = [] }
  values.forEach((v, i) => { if (typeof v === 'number' && Number.isFinite(v)) cur.push([X(i), Y(v)]); else flush() })
  flush()
  const lastSeg = segs[segs.length - 1]
  return (
    <svg width={w} height={h} className="overflow-visible" aria-hidden>
      {fill && lastSeg && <path d={`${lastSeg}L${w - 1},${h}L${lastSeg.slice(1).split(',')[0]},${h}Z`} fill={color} opacity=".12" />}
      {segs.map((d, i) => <path key={i} d={d} fill="none" stroke={color} strokeWidth="1.5" strokeLinejoin="round" strokeLinecap="round" />)}
    </svg>
  )
}
