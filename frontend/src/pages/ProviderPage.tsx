import { useMemo } from 'react'
import { Link } from 'react-router-dom'
import { useAiQuery } from '../ai'
import { Card } from '../components/Card'
import { Stat } from '../components/Stat'
import { Badge, SourceBadges } from '../components/Badge'
import { Spark } from '../components/Spark'
import { PageHeader, ExportButtons } from '../components/Misc'
import { Async, EmptyState } from '../components/States'
import { DataTable } from '../components/DataTable'
import { ChartFrame } from '../components/ChartFrame'
import { C, modelColor } from '../colors'
import { providerOf, type Provider } from '../filters'
import { fmtAgo, fmtNum, fmtPct, fmtUsd, fmtInt } from '../format'
import { TokenTimeline, TokenBreakdown, RequestsPerModel, CostTrend, ProjectUsage, HourHeat, cacheHit, COST_LABEL } from './aiBlocks'

export function ModelCard({ m, all, provider }: { m: any; all: string[]; provider: 'claude' | 'fable' }) {
  const cw = (m.cache_write_5m ?? 0) + (m.cache_write_1h ?? 0) + (m.cache_write_other ?? 0)
  const col = modelColor(m.model, all)
  return (
    <div className="card p-3.5 relative overflow-hidden" data-testid="model-card">
      <span className="absolute left-0 top-0 bottom-0 w-[3px]" style={{ background: col }} />
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0"><div className="font-semibold text-sm truncate">{m.display_name}</div><div className="text-2xs font-mono text-faint truncate" title="Exact model id">{m.model}</div></div>
        <Badge tone={provider}>{provider === 'fable' ? 'Fable' : 'Claude'}</Badge>
      </div>
      <div className="mt-2 flex items-end justify-between gap-2">
        <div><div className="text-2xl font-semibold num">{fmtNum(m.total)}</div><div className="text-2xs text-faint">tokens · {fmtPct(m.share_pct)} of all tracked</div></div>
        <Spark values={(m.trend ?? []).map((p: any) => p.v)} color={col} w={120} h={34} />
      </div>
      <dl className="mt-2 grid grid-cols-2 gap-x-4 gap-y-0.5 text-xs">
        {[['Input', fmtNum(m.input)], ['Output', fmtNum(m.output)], ['Cache read', fmtNum(m.cache_read)], ['Cache write', fmtNum(cw)], ['Requests', fmtInt(m.requests)], ['Sessions', fmtInt(m.sessions)],
          ['Est. cost', m.priced === false ? 'unpriced' : fmtUsd(m.cost_usd)], ['Last activity', fmtAgo(m.last_used)]].map(([k, v]) => <div key={k} className="flex justify-between border-b border-line/40 py-0.5"><dt className="text-muted">{k}</dt><dd className="num">{v}</dd></div>)}
      </dl>
      <div className="mt-2 text-2xs text-faint" title="Anthropic publishes no per-model token quota; limits are subscription-wide percentages.">Quota: <span className="text-muted">not exposed</span> — limits are shared across all models</div>
    </div>
  )
}

function Reconciliation() {
  const { q } = useAiQuery('/api/reconciliation')
  return (
    <Card title="Reconciliation — unattributed background usage" info="Claude Code's own cost-state snapshots are compared with what is written to transcripts. Any positive difference is usage that happened but is not in the transcripts (e.g. background requests), so tracked totals can slightly under-count.">
      <Async q={q} rows={2} h={60}>{(d) => {
        const items: any[] = d.items ?? []
        const un = items.filter((i) => (i.unattributed?.input ?? 0) + (i.unattributed?.output ?? 0) + (i.unattributed?.cache_read ?? 0) + (i.unattributed?.cache_write ?? 0) > 0)
        const tok = (x: any) => (x?.input ?? 0) + (x?.output ?? 0) + (x?.cache_read ?? 0) + (x?.cache_write ?? 0)
        const total = un.reduce((a, i) => a + tok(i.unattributed), 0)
        const cost = un.reduce((a, i) => a + (i.unattributed?.cost_usd ?? 0), 0)
        if (!items.length) return <EmptyState title="No cost-state snapshots to reconcile" hint="Snapshots appear when Claude Code writes its per-session cost state." />
        return (<div className="space-y-2">
          <div className="flex flex-wrap gap-4 text-xs"><span>Sessions/models compared: <b className="num">{items.length}</b></span><span>With unattributed usage: <b className="num">{un.length}</b></span>
            <span>Unattributed tokens: <b className="num">{fmtNum(total)}</b></span><span>Unattributed cost: <b className="num">{fmtUsd(cost)}</b> <span className="text-faint">({COST_LABEL})</span></span></div>
          <DataTable dense maxHeight={220} rows={un.slice(0, 50)} rowKey={(r: any) => r.session_id + r.model} defaultSort={{ key: 'tok', dir: 'desc' }}
            columns={[
              { key: 'session', header: 'Session', render: (r: any) => <Link className="font-mono hover:underline" to={`/sessions/${r.session_id}`}>{r.session_id.slice(0, 8)}</Link> },
              { key: 'model', header: 'Model', render: (r: any) => <span className="font-mono text-2xs">{r.model}</span>, sort: (r: any) => r.model },
              { key: 'tok', header: 'Unattributed tokens', align: 'right', render: (r: any) => fmtNum(tok(r.unattributed)), sort: (r: any) => tok(r.unattributed) },
              { key: 'cost', header: 'Cost (est.)', align: 'right', render: (r: any) => fmtUsd(r.unattributed?.cost_usd), sort: (r: any) => r.unattributed?.cost_usd },
            ]} />
        </div>)
      }}</Async>
    </Card>
  )
}

export default function ProviderPage({ provider }: { provider: Exclude<Provider, 'combined'> }) {
  const isFable = provider === 'fable'
  const { q: ov, params } = useAiQuery('/api/overview', undefined, provider)
  const { q: models } = useAiQuery('/api/models', undefined, provider)
    const mine: any[] = useMemo(() => (models.data ?? []).filter((m: any) => providerOf(m.model) === provider && m.total > 0), [models.data, provider])
  const all = mine.map((m) => m.model)
  const t = ov.data?.totals
  const accent = isFable ? C.fable : C.claude
  const accentName = isFable ? 'text-fable' : 'text-claude'
  return (
    <div>
      <PageHeader title={<span className={accentName}>{isFable ? 'Fable' : 'Claude'}</span>}
        sub={isFable ? 'Fable models (ids containing “fable”) are served through Claude Code on this machine; usage comes from the same local transcripts as Claude.' : 'Claude models used through Claude Code, read from local transcripts. Fable models are shown separately.'}
        right={<ExportButtons kind="events" params={{ from: params.from, to: params.to, models: mine.map((m) => m.model).join(',') }} />} />
      {isFable && (
        <div className="card border-fable/40 bg-fable/5 px-3.5 py-2.5 mb-3 text-xs" role="note">
          <b>Fable credits/quota: not exposed</b> — subscription limits are shared across all models. There is no separate Fable app, credit balance or quota on this machine, and none is inferred from token counts.
        </div>
      )}
      <Async q={ov} rows={3}>{() => (
        <div className="grid grid-cols-2 lg:grid-cols-5 gap-3 mb-3">
          <Stat label="Tokens" value={fmtNum(t?.total)} sub={`fresh (excl. cache read): ${fmtNum(t?.fresh_total)}`} accent={accent} badges={<SourceBadges {...ov.data?.metrics?.tokens} />} />
          <Stat label="Requests" value={fmtInt(t?.requests)} sub={`${fmtInt(t?.sessions)} sessions`} accent={accent} />
          <Stat label="Output tokens" value={fmtNum(t?.output)} sub={`thinking ${fmtNum(t?.thinking)}`} accent={accent} />
          <Stat label="Cache hit ratio" value={fmtPct(cacheHit(t) == null ? null : (cacheHit(t) as number) * 100)} sub="cache_read ÷ (in + cache_read + cache_write)" accent={accent} />
          <Stat label="Est. cost" value={fmtUsd(t?.cost_usd)} sub={COST_LABEL} accent={accent} info="Computed from public API list prices. Subscription plans are not billed per token, so this is not what you pay." badges={<SourceBadges {...ov.data?.metrics?.cost_usd} />} />
        </div>
      )}</Async>
      {t && t.total === 0 ? (
        <Card><EmptyState title={`No ${isFable ? 'Fable' : 'Claude'} usage in this range`} hint={isFable ? 'Widen the range (e.g. 30 days) — Fable usage only appears when a transcript contains a model id with “fable”.' : 'Widen the date range or clear the model/project filter.'} /></Card>
      ) : (<>
        <h2 className="text-2xs uppercase tracking-wider text-muted mb-1.5">Models detected ({mine.length})</h2>
        <Async q={models} rows={2}>{() => mine.length ? <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3 mb-3">{mine.map((m) => <ModelCard key={m.model} m={m} all={all} provider={provider} />)}</div> : <EmptyState />}</Async>
        <div className="grid gap-3 xl:grid-cols-2">
          <TokenTimeline forced={provider} />
          <TokenBreakdown forced={provider} />
          <CostTrend forced={provider} />
          <RequestsPerModel forced={provider} />
          <ProjectUsage forced={provider} />
          <HourHeat forced={provider} />
        </div>
      </>)}
      {!isFable && <div className="mt-3"><Reconciliation /></div>}
    </div>
  )
}
