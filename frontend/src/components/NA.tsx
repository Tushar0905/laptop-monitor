import type { ReactNode } from 'react'

/** Renders "N/A" with the backend's note as tooltip. Never a fake zero. */
export function NA({ note, className = '' }: { note?: string | null; className?: string }) {
  return (
    <span className={`text-faint cursor-help ${className}`} title={note ?? 'Not available'} data-testid="na">N/A</span>
  )
}

/** Show formatted value or N/A when null/undefined/NaN. */
export function V({ v, f = String, note, unit }: { v: number | string | null | undefined; f?: (n: any) => string; note?: string | null; unit?: ReactNode }) {
  if (v === null || v === undefined || (typeof v === 'number' && !Number.isFinite(v))) return <NA note={note} />
  return <span className="num">{f(v)}{unit}</span>
}
