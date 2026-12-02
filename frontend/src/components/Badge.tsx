import type { ReactNode } from 'react'

export type Tone = 'neutral' | 'ok' | 'warn' | 'bad' | 'info' | 'claude' | 'fable'
const TONES: Record<Tone, string> = {
  neutral: 'text-muted border-line bg-panel2',
  ok: 'text-ok border-ok/40 bg-ok/10',
  warn: 'text-warn border-warn/40 bg-warn/10',
  bad: 'text-bad border-bad/40 bg-bad/10',
  info: 'text-accent border-accent/40 bg-accent/10',
  claude: 'text-claude border-claude/40 bg-claude/10',
  fable: 'text-fable border-fable/40 bg-fable/10',
}
export function Badge({ tone = 'neutral', children, title, className = '' }: { tone?: Tone; children: ReactNode; title?: string; className?: string }) {
  return <span title={title} className={`inline-flex items-center gap-1 rounded-full border px-2 py-px text-2xs font-medium whitespace-nowrap ${TONES[tone]} ${className}`}>{children}</span>
}

export function accuracyTone(a?: string | null): Tone {
  return a === 'actual' || a === 'exact' ? 'ok' : a === 'estimate' ? 'warn' : a === 'unavailable' ? 'neutral' : 'info'
}
/** Source + accuracy badges from API `metrics.*`/limit windows. */
export function SourceBadges({ source, accuracy, note }: { source?: string | null; accuracy?: string | null; note?: string | null }) {
  if (!source && !accuracy) return null
  return (
    <span className="inline-flex gap-1" title={note ?? undefined}>
      {source && <Badge>src: {source}</Badge>}
      {accuracy && <Badge tone={accuracyTone(accuracy)}>{accuracy}</Badge>}
    </span>
  )
}
