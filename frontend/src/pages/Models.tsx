import { useMemo } from 'react'
import { useAiQuery } from '../ai'
import { Card } from '../components/Card'
import { Badge } from '../components/Badge'
import { DataTable } from '../components/DataTable'
import { PageHeader } from '../components/Misc'
import { Async, EmptyState } from '../components/States'
import { Spark } from '../components/Spark'
import { modelColor } from '../colors'
import { modelsForProvider, providerOf } from '../filters'
import { fmtAgo, fmtInt, fmtNum, fmtPct, fmtUsd } from '../format'
import { COST_LABEL } from './aiBlocks'

export default function Models() {
  const { q, filters } = useAiQuery('/api/models')
  const rows: any[] = useMemo(() => {
    let r: any[] = q.data ?? []
    r = r.filter((m) => filters.provider === 'combined' || providerOf(m.model) === filters.provider)
    if (filters.models.length) r = r.filter((m) => modelsForProvider(filters.models, filters.provider).includes(m.model))
    return r
  }, [q.data, filters.provider, filters.models])
  const all = rows.map((r) => r.model)
  return (
    <div>
      <PageHeader title="Models" sub={`Every model seen in the selected range. Cost is an ${COST_LABEL}.`} />
      <Card pad={false}>
        <Async q={q} rows={4}>{() => rows.length === 0 ? <EmptyState hint="Try a wider range or clear the model/provider filter." /> : (
          <DataTable rows={rows} rowKey={(m) => m.model} defaultSort={{ key: 'total', dir: 'desc' }} columns={[
            { key: 'model', header: 'Model', sort: (m) => m.display_name, render: (m) => <div className="flex items-center gap-2"><span className="h-2.5 w-2.5 rounded-sm" style={{ background: modelColor(m.model, all) }} /><div><div className="font-medium">{m.display_name}</div><div className="font-mono text-2xs text-faint">{m.model}</div></div></div> },
            { key: 'prov', header: 'Provider', sort: (m) => providerOf(m.model), render: (m) => <Badge tone={providerOf(m.model)}>{providerOf(m.model) === 'fable' ? 'Fable' : 'Claude'}</Badge> },
            { key: 'total', header: 'Tokens', align: 'right', sort: (m) => m.total, render: (m) => fmtNum(m.total) },
            { key: 'share', header: 'Share', align: 'right', sort: (m) => m.share_pct, render: (m) => fmtPct(m.share_pct) },
            { key: 'input', header: 'Input', align: 'right', sort: (m) => m.input, render: (m) => fmtNum(m.input) },
            { key: 'output', header: 'Output', align: 'right', sort: (m) => m.output, render: (m) => fmtNum(m.output) },
            { key: 'cr', header: 'Cache read', align: 'right', sort: (m) => m.cache_read, render: (m) => fmtNum(m.cache_read) },
            { key: 'cw', header: 'Cache write', align: 'right', sort: (m) => m.cache_write_5m + m.cache_write_1h + m.cache_write_other, render: (m) => fmtNum(m.cache_write_5m + m.cache_write_1h + m.cache_write_other) },
            { key: 'req', header: 'Requests', align: 'right', sort: (m) => m.requests, render: (m) => fmtInt(m.requests) },
            { key: 'sess', header: 'Sessions', align: 'right', sort: (m) => m.sessions, render: (m) => fmtInt(m.sessions) },
            { key: 'avg', header: 'Avg tok/req', align: 'right', sort: (m) => m.avg_tokens_per_request, render: (m) => fmtNum(m.avg_tokens_per_request) },
            { key: 'cost', header: 'Est. cost', align: 'right', info: COST_LABEL, sort: (m) => m.cost_usd, render: (m) => (m.priced === false ? <span title="No list price known">unpriced</span> : fmtUsd(m.cost_usd)) },
            { key: 'last', header: 'Last used', sort: (m) => m.last_used, render: (m) => <span title={new Date(m.last_used).toLocaleString()}>{fmtAgo(m.last_used)}</span> },
            { key: 'trend', header: 'Trend', render: (m) => <Spark values={(m.trend ?? []).map((p: any) => p.v)} color={modelColor(m.model, all)} w={80} h={22} /> },
          ]} />
        )}</Async>
      </Card>
    </div>
  )
}
