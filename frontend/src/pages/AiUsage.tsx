import { useAiQuery } from '../ai'
import { Stat } from '../components/Stat'
import { SourceBadges } from '../components/Badge'
import { PageHeader, ExportButtons } from '../components/Misc'
import { Async } from '../components/States'
import { C } from '../colors'
import { fmtInt, fmtNum, fmtPct, fmtUsd } from '../format'
import { TokenTimeline, ProviderSplit, TokenBreakdown, RequestsPerModel, CostTrend, ProjectUsage, HourHeat, ModelDonut, cacheHit, COST_LABEL } from './aiBlocks'

export default function AiUsage() {
  const { q, params } = useAiQuery('/api/overview')
  const t = q.data?.totals
  const hit = cacheHit(t)
  return (
    <div>
      <PageHeader title="AI Usage" sub="Claude and Fable usage read from local Claude Code transcripts. Filters in the top bar apply to every card."
        right={<><ExportButtons kind="events" params={params} /><ExportButtons kind="daily" params={params} /></>} />
      <Async q={q} rows={2}>{(d) => (
        <div className="grid grid-cols-2 lg:grid-cols-5 gap-3 mb-3">
          <Stat label="Total tokens" value={fmtNum(t.total)} sub={`fresh: ${fmtNum(t.fresh_total)} (excl. cache reads)`} accent={C.claude} badges={<SourceBadges {...d.metrics?.tokens} />} />
          <Stat label="Requests" value={fmtInt(t.requests)} sub={`${fmtInt(t.sessions)} sessions`} accent={C.claude} />
          <Stat label="Output" value={fmtNum(t.output)} sub={`thinking ${fmtNum(t.thinking)}`} accent={C.claude} />
          <Stat label="Cache hit ratio" value={fmtPct(hit == null ? null : hit * 100)} sub="cache_read ÷ (in + cache_read + cache_write)" accent={C.claude} />
          <Stat label="Est. cost" value={fmtUsd(t.cost_usd)} sub={COST_LABEL} info="Computed from public API list prices; subscriptions are not billed per token." accent={C.claude} badges={<SourceBadges {...d.metrics?.cost_usd} />} />
        </div>
      )}</Async>
      <div className="grid gap-3 xl:grid-cols-2">
        <div className="xl:col-span-2"><TokenTimeline /></div>
        <ProviderSplit />
        <TokenBreakdown />
        <ModelDonut />
        <RequestsPerModel />
        <CostTrend />
        <ProjectUsage />
        <div className="xl:col-span-2"><HourHeat /></div>
      </div>
    </div>
  )
}
