// Laptop data access: live SSE slice + REST snapshot (storage/info/battery) + stale guard.
import type { ReactNode } from 'react'
import { useApi } from './hooks'
import { useLive, useStale } from './live'
import type { SysLatest, SysSnapshot } from './api'
import { staleMessage } from './stale'
import { fmtAgo } from './format'
import { AlertTriangle } from 'lucide-react'

export function useSystem() {
  const rest = useApi<SysSnapshot>('/api/system', undefined, { refreshMs: 10000 })
  const live = useLive((s) => s.system)
  const st = useStale()
  // Prefer the SSE payload when fresh; fall back to the REST snapshot only if SSE has never delivered.
  const latest: SysLatest | undefined = live ?? rest.data?.latest
  return { latest, storage: rest.data?.storage, info: rest.data?.info, health: rest.data?.health, stale: st.stale, st, error: rest.error, loading: rest.loading && !latest, reload: rest.reload, rest }
}

/** Wraps live content: greys values and shows a banner whenever data is stale. */
export function LiveGuard({ stale, children, className = '' }: { stale: boolean; children: ReactNode; className?: string }) {
  const st = useStale()
  return (
    <div className={className}>
      {stale && (
        <div className="mb-3 flex items-center gap-2 rounded-lg border border-warn/50 bg-warn/10 px-3 py-1.5 text-xs text-warn" role="status" data-testid="stale-note">
          <AlertTriangle size={13} /> STALE — {staleMessage(st) || 'live data unavailable'} {st.lastSystemAt ? `(last sample ${fmtAgo(st.lastSystemAt, st.now)})` : ''}
        </div>
      )}
      <div className={stale ? 'stale-fade' : ''} aria-busy={stale}>{children}</div>
    </div>
  )
}
