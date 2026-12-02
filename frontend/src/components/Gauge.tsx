import { NA } from './NA'
import { thresholdColor } from '../colors'

/** Circular gauge. `value` is 0..100 or null (renders N/A). */
export function Gauge({ value, label, size = 84, note, color, sub, warn = 75, bad = 90 }: {
  value: number | null | undefined; label: string; size?: number; note?: string | null; color?: string; sub?: string; warn?: number; bad?: number
}) {
  const r = size / 2 - 7, c = 2 * Math.PI * r
  const v = value == null ? null : Math.max(0, Math.min(100, value))
  const col = color ?? thresholdColor(v, warn, bad)
  return (
    <div className="flex flex-col items-center gap-1" role="img" aria-label={`${label}: ${v == null ? 'not available' : v.toFixed(0) + '%'}`}>
      <div className="relative" style={{ width: size, height: size }}>
        <svg width={size} height={size} className="-rotate-90">
          <circle cx={size / 2} cy={size / 2} r={r} fill="none" stroke="rgb(var(--line))" strokeWidth="6" />
          {v != null && <circle cx={size / 2} cy={size / 2} r={r} fill="none" stroke={col} strokeWidth="6" strokeLinecap="round" strokeDasharray={`${(v / 100) * c} ${c}`} style={{ transition: 'stroke-dasharray .4s' }} />}
        </svg>
        <div className="absolute inset-0 grid place-items-center text-base font-semibold num">{v == null ? <NA note={note} className="text-xs" /> : `${v.toFixed(0)}%`}</div>
      </div>
      <div className="text-2xs text-muted text-center">{label}</div>
      {sub && <div className="text-2xs text-faint -mt-1 num">{sub}</div>}
    </div>
  )
}

export function Bar({ pct, color, height = 6, title }: { pct: number | null | undefined; color?: string; height?: number; title?: string }) {
  if (pct == null) return <NA note={title} className="text-2xs" />
  const v = pct == null ? 0 : Math.max(0, Math.min(100, pct))
  return (
    <div className="w-full rounded-full bg-line/70 overflow-hidden" style={{ height }} title={title} role="progressbar" aria-valuenow={Math.round(v)} aria-valuemin={0} aria-valuemax={100}>
      <div className="h-full rounded-full transition-[width] duration-300" style={{ width: `${v}%`, background: color ?? thresholdColor(pct) }} />
    </div>
  )
}
