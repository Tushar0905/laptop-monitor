import { useState, type ReactNode } from 'react'
import { Download } from 'lucide-react'
import { qs, type Params } from '../api'
import { NA } from './NA'

export function PageHeader({ title, sub, right }: { title: ReactNode; sub?: ReactNode; right?: ReactNode }) {
  return (
    <div className="flex flex-wrap items-end justify-between gap-2 mb-3">
      <div><h1 className="text-lg font-semibold tracking-tight">{title}</h1>{sub && <p className="text-xs text-muted mt-0.5 max-w-3xl">{sub}</p>}</div>
      {right && <div className="flex items-center gap-2 flex-wrap">{right}</div>}
    </div>
  )
}

export function ExportButtons({ kind, params }: { kind: string; params?: Params }) {
  return (
    <span className="inline-flex gap-1">
      {['csv', 'json'].map((f) => (
        <a key={f} className="btn" href={`/api/export${qs({ ...params, kind, format: f })}`} download><Download size={12} />{kind} .{f}</a>
      ))}
    </span>
  )
}

export function Segmented<T extends string>({ value, options, onChange, label }: { value: T; options: { value: T; label: ReactNode }[]; onChange: (v: T) => void; label?: string }) {
  return (
    <div className="inline-flex rounded-lg border border-line bg-panel2 p-0.5" role="group" aria-label={label}>
      {options.map((o) => (
        <button key={o.value} aria-pressed={o.value === value} onClick={() => onChange(o.value)}
          className={`px-2.5 py-0.5 rounded-md text-xs transition-colors ${o.value === value ? 'bg-accent/20 text-fg' : 'text-muted hover:text-fg'}`}>{o.label}</button>
      ))}
    </div>
  )
}

export function Toggle({ on, onChange, label }: { on: boolean; onChange: (v: boolean) => void; label: string }) {
  return (
    <button role="switch" aria-checked={on} aria-label={label} onClick={() => onChange(!on)}
      className={`relative h-5 w-9 rounded-full border transition-colors ${on ? 'bg-accent/40 border-accent/60' : 'bg-panel2 border-line'}`}>
      <span className={`absolute top-0.5 h-3.5 w-3.5 rounded-full bg-fg transition-all ${on ? 'left-[18px]' : 'left-0.5'}`} />
    </button>
  )
}

export function KV({ k, v, note }: { k: ReactNode; v: ReactNode | null | undefined; note?: string | null }) {
  return (
    <div className="flex items-baseline justify-between gap-3 py-1 border-b border-line/40 last:border-0 text-xs">
      <span className="text-muted">{k}</span>
      <span className="num text-right break-words min-w-0">{v === null || v === undefined ? <NA note={note} /> : v}</span>
    </div>
  )
}

export function useToggleSet<T>(initial: T[] = []) {
  const [s, setS] = useState<Set<T>>(new Set(initial))
  return [s, (v: T) => setS((p) => { const n = new Set(p); n.has(v) ? n.delete(v) : n.add(v); return n })] as const
}
