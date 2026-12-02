import { useApi } from '../hooks'
import { useNow, useLive } from '../live'
import { Card } from '../components/Card'
import { Badge } from '../components/Badge'
import { DataTable } from '../components/DataTable'
import { PageHeader } from '../components/Misc'
import { Async, EmptyState } from '../components/States'
import { Link } from 'react-router-dom'
import { fmtAgo, fmtNum, fmtUsd, fmtClock } from '../format'
import { providerOf } from '../filters'

export const statusTone = (s: string) => (s === 'busy' ? 'ok' : s === 'waiting' ? 'warn' : 'neutral') as 'ok' | 'warn' | 'neutral'

export function EventFeed({ events, limit = 30 }: { events: any[]; limit?: number }) {
  const now = useNow(5000)
  if (!events.length) return <EmptyState title="No recent AI activity" />
  return (
    <ul className="divide-y divide-line/50 text-xs" aria-live="polite">
      {events.slice(0, limit).map((e) => (
        <li key={e.id} className="flex items-center gap-2 py-1.5">
          <span className="text-faint num w-[58px] shrink-0" title={new Date(e.ts).toLocaleString()}>{fmtClock(e.ts).slice(0, 8)}</span>
          <Badge tone={providerOf(e.model)}>{e.model.replace('claude-', '')}</Badge>
          <Link className="truncate hover:underline" to={`/sessions/${e.session_id}`}>{e.project_name}</Link>
          {e.is_sidechain && <Badge title="sub-agent request">sub-agent</Badge>}
          <span className="ml-auto num text-muted whitespace-nowrap">in {fmtNum(e.input + e.cache_read + e.cache_write)} · out {fmtNum(e.output)}</span>
          <span className="num w-14 text-right" title="API list-price estimate">{fmtUsd(e.cost_usd)}</span>
          <span className="text-faint w-14 text-right">{fmtAgo(e.ts, now)}</span>
        </li>
      ))}
    </ul>
  )
}

export default function Live() {
  const q = useApi<any>('/api/live', undefined, { onUsage: true, onLive: true, refreshMs: 15000 })
  const now = useNow(5000)
  useLive((s) => s.liveV)
  return (
    <div>
      <PageHeader title="Live Activity" sub="Running Claude Code sessions and the most recent AI requests. Updates when new usage is ingested." />
      <Async q={q} rows={4}>{(d) => (<div className="grid gap-3 xl:grid-cols-5">
        <Card title={`Active Claude Code sessions (${d.active_sessions.length})`} className="xl:col-span-2" pad={false}>
          {d.active_sessions.length ? <DataTable dense rows={d.active_sessions} rowKey={(s: any) => s.pid} columns={[
            { key: 'pid', header: 'PID', render: (s: any) => <span className="font-mono">{s.pid}</span> },
            { key: 'proj', header: 'Project', render: (s: any) => s.session_id ? <Link className="hover:underline" to={`/sessions/${s.session_id}`}>{s.project_name ?? '—'}</Link> : (s.project_name ?? '—') },
            { key: 'st', header: 'Status', render: (s: any) => <Badge tone={statusTone(s.status)}>{s.status}</Badge> },
            { key: 'model', header: 'Last model', render: (s: any) => s.model_last ? <span className="font-mono text-2xs">{s.model_last.replace('claude-', '')}</span> : <span className="text-faint" title="No usage recorded yet for this session">—</span> },
            { key: 'upd', header: 'Updated', render: (s: any) => fmtAgo(s.updated_at, now) },
          ]} /> : <EmptyState title="No active Claude Code sessions" />}
        </Card>
        <Card title="Recent AI requests" sub="Newest first · cost is an API list-price estimate" className="xl:col-span-3"><EventFeed events={d.recent_events} limit={50} /></Card>
      </div>)}</Async>
    </div>
  )
}
