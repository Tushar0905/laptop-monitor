import type { ReactNode } from 'react'
import { Info as InfoIcon } from 'lucide-react'

export function Info({ text }: { text: ReactNode }) {
  return (
    <span className="relative group inline-flex align-middle ml-1" tabIndex={0} aria-label={typeof text === 'string' ? text : 'More information'}>
      <InfoIcon size={12} className="text-faint group-hover:text-fg group-focus:text-fg" />
      <span role="tooltip" className="pointer-events-none absolute z-40 left-1/2 -translate-x-1/2 top-full mt-1 w-60 rounded-md border border-line bg-panel2 p-2 text-2xs font-normal normal-case tracking-normal text-fg shadow-xl opacity-0 group-hover:opacity-100 group-focus:opacity-100 transition-opacity">{text}</span>
    </span>
  )
}

export function Card({ title, sub, right, children, className = '', pad = true, info }: {
  title?: ReactNode; sub?: ReactNode; right?: ReactNode; children?: ReactNode; className?: string; pad?: boolean; info?: ReactNode
}) {
  return (
    <section className={`card ${className}`}>
      {(title || right) && (
        <header className="flex items-start justify-between gap-2 px-3.5 pt-2.5 pb-1">
          <div className="min-w-0">
            <h3 className="text-2xs font-medium uppercase tracking-wider text-muted truncate">{title}{info && <Info text={info} />}</h3>
            {sub && <div className="text-2xs text-faint mt-0.5">{sub}</div>}
          </div>
          {right && <div className="flex items-center gap-1.5 shrink-0">{right}</div>}
        </header>
      )}
      <div className={pad ? 'px-3.5 pb-3 pt-1.5' : ''}>{children}</div>
    </section>
  )
}
