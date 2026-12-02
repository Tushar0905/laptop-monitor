import type { ReactNode } from 'react'
import { Info } from './Card'

export function Stat({ label, value, sub, info, accent, right, badges, className = '' }: {
  label: ReactNode; value: ReactNode; sub?: ReactNode; info?: ReactNode; accent?: string; right?: ReactNode; badges?: ReactNode; className?: string
}) {
  return (
    <div className={`card px-3.5 py-2.5 min-w-0 relative overflow-hidden ${className}`}>
      {accent && <span className="absolute left-0 top-0 bottom-0 w-[3px]" style={{ background: accent }} />}
      <div className="flex items-start justify-between gap-2">
        <div className="text-2xs font-medium uppercase tracking-wider text-muted truncate">{label}{info && <Info text={info} />}</div>
        {right}
      </div>
      <div className="mt-1 text-[22px] leading-7 font-semibold num truncate">{value}</div>
      {sub && <div className="mt-0.5 text-2xs text-faint truncate [&_svg]:max-w-full">{sub}</div>}
      {badges && <div className="mt-1 flex flex-wrap gap-1">{badges}</div>}
    </div>
  )
}
