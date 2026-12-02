import type { ReactNode } from 'react'
import { AlertTriangle, Inbox, RefreshCw } from 'lucide-react'
import type { Query } from '../hooks'

export function Skeleton({ className = '', h = 16 }: { className?: string; h?: number }) {
  return <div className={`animate-pulse rounded-md bg-line/60 ${className}`} style={{ height: h }} aria-hidden />
}
export function LoadingBlock({ rows = 4, h = 120 }: { rows?: number; h?: number }) {
  return <div className="space-y-2" role="status" aria-label="Loading"><Skeleton h={h} />{Array.from({ length: rows - 1 }, (_, i) => <Skeleton key={i} h={14} className={i % 2 ? 'w-2/3' : 'w-full'} />)}</div>
}
export function EmptyState({ title = 'No data in this range', hint, icon }: { title?: string; hint?: ReactNode; icon?: ReactNode }) {
  return (
    <div className="flex flex-col items-center justify-center gap-1.5 py-8 text-center text-muted" data-testid="empty">
      {icon ?? <Inbox size={22} className="text-faint" />}
      <div className="text-xs font-medium text-fg">{title}</div>
      {hint && <div className="text-2xs max-w-md">{hint}</div>}
    </div>
  )
}
export function ErrorState({ error, onRetry }: { error: Error | string; onRetry?: () => void }) {
  return (
    <div className="flex flex-col items-center gap-2 py-6 text-center" role="alert" data-testid="error">
      <AlertTriangle size={20} className="text-bad" />
      <div className="text-xs font-medium">Could not load data</div>
      <div className="text-2xs text-muted max-w-md break-words">{typeof error === 'string' ? error : error.message}</div>
      {onRetry && <button className="btn" onClick={onRetry}><RefreshCw size={12} /> Retry</button>}
    </div>
  )
}

/** Handles loading skeleton / error / data for a query. */
export function Async<T>({ q, children, h = 120, rows = 3 }: { q: Query<T>; children: (d: T) => ReactNode; h?: number; rows?: number }) {
  if (q.data === undefined) {
    if (q.error) return <ErrorState error={q.error} onRetry={q.reload} />
    return <LoadingBlock h={h} rows={rows} />
  }
  return <>{children(q.data)}{q.error && <div className="mt-1 text-2xs text-warn">Refresh failed: {q.error.message} (showing last data)</div>}</>
}
