import { useState } from 'react'
import { Copy } from 'lucide-react'
import { useApi } from '../hooks'
import { Card } from '../components/Card'
import { Badge, SourceBadges } from '../components/Badge'
import { Bar } from '../components/Gauge'
import { DataTable } from '../components/DataTable'
import { PageHeader } from '../components/Misc'
import { Async, EmptyState } from '../components/States'
import { fmtAgo, fmtTime, fmtUsd } from '../format'

const LABEL: Record<string, string> = { five_hour: '5-hour window', seven_day: '7-day window', spend_limit: 'Spend limit' }

export function LimitWindow({ w, compact }: { w: any; compact?: boolean }) {
  const ok = w.status === 'current' && w.used_pct != null
  const expired = w.status === 'expired'
  return (
    <div className="card p-3.5" data-testid="limit-window">
      <div className="flex items-center justify-between gap-2"><div className="font-medium text-sm">{LABEL[w.window] ?? w.window}</div><SourceBadges source={w.source} accuracy={w.accuracy} note={w.note} /></div>
      {ok ? (<>
        <div className="mt-2 flex items-baseline gap-2"><span className="text-2xl font-semibold num">{Number(w.used_pct).toFixed(0)}%</span><span className="text-xs text-muted">used</span></div>
        <div className="mt-1.5"><Bar pct={w.used_pct} /></div>
        <div className="mt-1.5 text-2xs text-muted">{w.resets_at_ms ? <>Resets {fmtAgo(w.resets_at_ms)} · {fmtTime(w.resets_at_ms)}</> : 'Reset time unknown'}{w.last_verified_at ? <> · verified {fmtAgo(w.last_verified_at)}</> : null}</div>
        {w.used_usd != null && w.limit_usd != null && <div className="text-2xs text-muted">Spend: {fmtUsd(w.used_usd)} of {fmtUsd(w.limit_usd)}</div>}
      </>) : expired ? (
        <div className="mt-2 opacity-60" data-testid="limit-expired"><div className="text-sm">Expired — last known {w.used_pct != null ? `${Number(w.used_pct).toFixed(0)}%` : 'N/A'}{(w.last_verified_at ?? w.captured_at) ? <> (captured {fmtAgo(w.last_verified_at ?? w.captured_at)})</> : null}</div>{!compact && <div className="text-2xs text-muted mt-1">This window has reset since the snapshot; the value is not current.</div>}</div>
      ) : (
        <div className="mt-2"><div className="text-sm text-faint" data-testid="limit-na">Not available</div>{!compact && <div className="text-2xs text-muted mt-1">{w.note}</div>}</div>
      )}
    </div>
  )
}

export default function Limits() {
  const q = useApi<any>('/api/limits', undefined, { refreshMs: 30000, onUsage: true })
  const admin = useApi<any>('/api/admin-usage')
  const [copied, setCopied] = useState(false)
  return (
    <div>
      <PageHeader title="Usage Limits" sub="Subscription limits are percentages with reset times, shared across all models. They are never converted to tokens, and never added to API-billing figures." />
      <Async q={q} rows={3}>{(d) => (<div className="space-y-3">
        <div className="grid gap-3 md:grid-cols-3">{d.windows.map((w: any) => <LimitWindow key={w.window} w={w} />)}</div>
        {!d.statusline_configured && (
          <Card title="Enable limit percentages (opt-in status line)">
            <p className="text-xs text-muted mb-2">Claude Code only exposes limit percentages to its status line. This dashboard never edits <code>~/.claude/settings.json</code>; add this yourself if you want live percentages:</p>
            <div className="relative"><pre className="rounded-md bg-panel2 border border-line p-2.5 pr-24 text-2xs whitespace-pre-wrap break-all font-mono" data-testid="setup-text">{d.setup_instructions}</pre>
              <button className="btn absolute top-1.5 right-1.5" onClick={() => { void navigator.clipboard?.writeText(d.setup_instructions).then(() => setCopied(true)).catch(() => {}) }}><Copy size={12} />{copied ? 'Copied' : 'Copy'}</button></div>
          </Card>)}
        <div className="grid gap-3 md:grid-cols-3">
          {([['API rate limits', d.api_rate_limits], ['Remaining tokens', d.remaining_tokens], ['Per-model quota', d.per_model_quota]] as [string, any][]).map(([t, x]) => (
            <Card key={t} title={t}><div className="text-sm text-faint">{x?.status === 'unavailable' ? 'Not available' : x?.status}</div><div className="text-2xs text-muted mt-1">{x?.note}</div></Card>))}
        </div>
        <Card title="Limit-hit events" sub="Times Claude Code reported a rejected or warning limit status in transcripts" pad={false}>
          {d.limit_events?.length ? <DataTable dense maxHeight={320} rows={d.limit_events} rowKey={(e: any) => e.ts + (e.session_id ?? '')} defaultSort={{ key: 'ts', dir: 'desc' }} columns={[
            { key: 'ts', header: 'When', sort: (e: any) => e.ts, render: (e: any) => <span title={fmtTime(e.ts)}>{fmtAgo(e.ts)}</span> },
            { key: 'type', header: 'Window', sort: (e: any) => e.limit_type, render: (e: any) => LABEL[e.limit_type] ?? e.limit_type },
            { key: 'status', header: 'Status', render: (e: any) => <Badge tone={e.status === 'rejected' ? 'bad' : 'warn'}>{e.status}</Badge> },
            { key: 'over', header: 'Overage', render: (e: any) => e.overage_status ?? '—' },
            { key: 'resets', header: 'Resets at', sort: (e: any) => e.resets_at_ms, render: (e: any) => fmtTime(e.resets_at_ms) },
            { key: 'sid', header: 'Session', render: (e: any) => <span className="font-mono text-2xs">{e.session_id?.slice(0, 8)}</span> },
          ]} /> : <EmptyState title="No limit events recorded" />}
        </Card>
      </div>)}</Async>
      <div className="mt-3"><Card title="API billing (Anthropic Admin API)" info="Billed API-organisation usage only. Separate from Claude Code subscription usage and never combined with it.">
        <Async q={admin} rows={1} h={40}>{(a) => (<div className="text-xs space-y-1">
          <div className="flex items-center gap-2"><Badge tone={a.status === 'ok' ? 'ok' : 'neutral'}>{a.status}</Badge><span className="text-muted">{a.detail}</span></div>
          {a.data ? <pre className="text-2xs bg-panel2 border border-line rounded p-2 overflow-auto max-h-60">{JSON.stringify(a.data, null, 2)}</pre> : <div className="text-faint">No API-billing data. {a.note}</div>}
        </div>)}</Async></Card></div>
    </div>
  )
}
