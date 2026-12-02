import { useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { useAiQuery } from '../ai'
import { Card } from '../components/Card'
import { Badge } from '../components/Badge'
import { DataTable, type SortState } from '../components/DataTable'
import { PageHeader } from '../components/Misc'
import { Async, EmptyState } from '../components/States'
import { Stat } from '../components/Stat'
import { ChartFrame, TimeChart } from '../components/ChartFrame'
import { C, modelColor } from '../colors'
import { fmtAgo, fmtDuration, fmtInt, fmtNum, fmtTime, fmtUsd, fmtHM } from '../format'
import { COST_LABEL } from './aiBlocks'

const SORT_KEYS: Record<string, string> = { total: 'total', cost: 'cost', requests: 'requests', last: 'last_ts', first: 'first_ts', dur: 'duration' }

export function Sessions() {
  const [sort, setSort] = useState<SortState>({ key: 'last', dir: 'desc' })
  const [page, setPage] = useState(1)
  const [qs, setQs] = useState('')
  const nav = useNavigate()
  const { q } = useAiQuery('/api/sessions', { sort: SORT_KEYS[sort.key] ?? 'last_ts', order: sort.dir, page, page_size: 25, q: qs || undefined })
  return (
    <div>
      <PageHeader title="Sessions" sub="Claude Code sessions in the selected range." right={<input className="input" placeholder="Search id, project…" aria-label="Search sessions" value={qs} onChange={(e) => { setQs(e.target.value); setPage(1) }} />} />
      <Card pad={false}><Async q={q} rows={5}>{(d) => (<>
        {d.items.length === 0 ? <EmptyState /> : <DataTable rows={d.items} rowKey={(s: any) => s.session_id} sort={sort} onSort={(s) => { setSort(s); setPage(1) }} onRowClick={(s: any) => nav(`/sessions/${s.session_id}`)} columns={[
          { key: 'id', header: 'Session', render: (s: any) => <div className="flex items-center gap-1.5"><span className="font-mono">{s.session_id.slice(0, 8)}</span>{s.live && <Badge tone="ok">live</Badge>}</div> },
          { key: 'project', header: 'Project', render: (s: any) => s.project_name },
          { key: 'models', header: 'Models', render: (s: any) => <span className="font-mono text-2xs">{s.models.map((m: string) => m.replace('claude-', '')).join(', ')}</span> },
          { key: 'total', sortKey: 'total', header: 'Session total', align: 'right', render: (s: any) => fmtNum(s.total) },
          { key: 'requests', sortKey: 'requests', header: 'Requests', align: 'right', render: (s: any) => fmtInt(s.requests) },
          { key: 'dur', sortKey: 'dur', header: 'Duration', align: 'right', render: (s: any) => fmtDuration(s.duration_ms / 1000) },
          { key: 'cost', sortKey: 'cost', header: 'Est. cost', align: 'right', info: COST_LABEL, render: (s: any) => fmtUsd(s.cost_usd) },
          { key: 'last', sortKey: 'last', header: 'Last activity', render: (s: any) => <span title={fmtTime(s.last_ts)}>{fmtAgo(s.last_ts)}</span> },
        ]} />}
        <div className="flex items-center justify-between px-3 py-2 text-xs text-muted border-t border-line">
          <span>{d.total} sessions</span>
          <span className="flex items-center gap-2"><button className="btn" disabled={page <= 1} onClick={() => setPage(page - 1)}>Prev</button>Page {page} / {Math.max(1, Math.ceil(d.total / d.page_size))}<button className="btn" disabled={page * d.page_size >= d.total} onClick={() => setPage(page + 1)}>Next</button></span>
        </div></>)}</Async></Card>
    </div>
  )
}

export function SessionDetail() {
  const { sid = '' } = useParams()
  const { q } = useAiQuery(`/api/sessions/${sid}`, { from: undefined })
  return (
    <div>
      <PageHeader title={<><Link to="/sessions" className="text-muted hover:underline">Sessions</Link> / <span className="font-mono">{sid.slice(0, 8)}</span></>} />
      <Async q={q} rows={3}>{(s) => {
        const tl = (s.timeline ?? []).map((e: any) => ({ t: e.ts, total: e.input + e.output + e.cache_read + e.cache_write, cost: e.cost_usd }))
        const models = (s.per_model ?? []).map((m: any) => m.model)
        return (<div className="space-y-3">
          <div className="grid grid-cols-2 lg:grid-cols-5 gap-3">
            <Stat label="Project" value={s.project_name} accent={C.claude} sub={s.live ? 'live now' : undefined} />
            <Stat label="Tokens" value={fmtNum(s.total)} accent={C.claude} /><Stat label="Requests" value={fmtInt(s.requests)} sub={`${s.subagent_requests} sub-agent`} accent={C.claude} />
            <Stat label="Duration" value={fmtDuration(s.duration_ms / 1000)} sub={fmtTime(s.first_ts)} accent={C.claude} /><Stat label="Est. cost" value={fmtUsd(s.cost_usd)} sub={COST_LABEL} accent={C.claude} />
          </div>
          <ChartFrame title="Request timeline" sub="Tokens per request">
            <TimeChart data={tl} series={[{ key: 'total', label: 'Tokens', color: C.claude, fmt: fmtNum }]} kind="bar" xKind="category" xFmt={fmtHM} yFmt={fmtNum} legend={false} />
          </ChartFrame>
          <Card title="Per model" pad={false}><DataTable dense rows={s.per_model ?? []} rowKey={(m: any) => m.model} columns={[
            { key: 'm', header: 'Model', render: (m: any) => <span style={{ color: modelColor(m.model, models) }}>{m.display_name}</span> },
            { key: 't', header: 'Tokens', align: 'right', render: (m: any) => fmtNum(m.total) }, { key: 'r', header: 'Requests', align: 'right', render: (m: any) => fmtInt(m.requests) },
            { key: 'c', header: 'Est. cost', align: 'right', render: (m: any) => fmtUsd(m.cost_usd) }]} /></Card>
          {s.reconciliation && <Card title="Reconciliation" info="Difference between Claude Code's cost-state snapshot and transcripts."><pre className="text-2xs overflow-auto max-h-48">{JSON.stringify(s.reconciliation, null, 2)}</pre></Card>}
        </div>)
      }}</Async>
    </div>
  )
}
export default Sessions
