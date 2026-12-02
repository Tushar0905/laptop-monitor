import { Link, useNavigate, useParams } from 'react-router-dom'
import { useState } from 'react'
import { useAiQuery } from '../ai'
import { Card } from '../components/Card'
import { DataTable } from '../components/DataTable'
import { PageHeader, Segmented } from '../components/Misc'
import { Async, EmptyState } from '../components/States'
import { Spark } from '../components/Spark'
import { Stat } from '../components/Stat'
import { ChartFrame, TimeChart } from '../components/ChartFrame'
import { C, modelColor } from '../colors'
import { fmtAgo, fmtDay, fmtInt, fmtNum, fmtUsd, fmtDuration } from '../format'
import { COST_LABEL } from './aiBlocks'

export function Projects() {
  const { q } = useAiQuery('/api/projects')
  const [s, setS] = useState('')
  const nav = useNavigate()
  return (
    <div>
      <PageHeader title="Projects" sub="Token usage grouped by Claude Code project directory." right={<input className="input" placeholder="Search projects…" aria-label="Search projects" value={s} onChange={(e) => setS(e.target.value)} />} />
      <Card pad={false}><Async q={q} rows={4}>{(rows: any[]) => {
        const f = rows.filter((p) => (p.name + p.display_path).toLowerCase().includes(s.toLowerCase()))
        return f.length === 0 ? <EmptyState /> : <DataTable rows={f} rowKey={(p) => p.id} defaultSort={{ key: 'total', dir: 'desc' }} onRowClick={(p) => nav(`/projects/${encodeURIComponent(p.id)}`)} columns={[
          { key: 'name', header: 'Project', sort: (p) => p.name, render: (p) => <div><div className="font-medium">{p.name}</div><div className="text-2xs text-faint">{p.display_path}</div></div> },
          { key: 'total', header: 'Tokens', align: 'right', sort: (p) => p.total, render: (p) => fmtNum(p.total) },
          { key: 'out', header: 'Output', align: 'right', sort: (p) => p.output, render: (p) => fmtNum(p.output) },
          { key: 'req', header: 'Requests', align: 'right', sort: (p) => p.requests, render: (p) => fmtInt(p.requests) },
          { key: 'sess', header: 'Sessions', align: 'right', sort: (p) => p.sessions, render: (p) => fmtInt(p.sessions) },
          { key: 'cost', header: 'Est. cost', align: 'right', info: COST_LABEL, sort: (p) => p.cost_usd, render: (p) => fmtUsd(p.cost_usd) },
          { key: 'last', header: 'Last activity', sort: (p) => p.last_activity, render: (p) => fmtAgo(p.last_activity) },
          { key: 'trend', header: 'Trend', render: (p) => <Spark values={(p.trend ?? []).map((x: any) => x.v)} color={C.claude} w={80} h={22} /> },
        ]} />
      }}</Async></Card>
    </div>
  )
}

export function ProjectDetail() {
  const { id = '' } = useParams()
  const { q } = useAiQuery(`/api/projects/${encodeURIComponent(id)}`, { from: undefined })
  const [b, setB] = useState<'daily' | 'weekly'>('daily')
  return (
    <div>
      <PageHeader title={<><Link to="/projects" className="text-muted hover:underline">Projects</Link> / {q.data?.name ?? id}</>} sub={q.data?.display_path} />
      <Async q={q} rows={3}>{(p) => {
        const models = Object.keys(p.models ?? {})
        return (<div className="space-y-3">
          <div className="grid grid-cols-2 lg:grid-cols-5 gap-3">
            <Stat label="Tokens" value={fmtNum(p.total)} accent={C.claude} /><Stat label="Requests" value={fmtInt(p.requests)} accent={C.claude} />
            <Stat label="Sessions" value={fmtInt(p.sessions)} accent={C.claude} /><Stat label="Est. cost" value={fmtUsd(p.cost_usd)} sub={COST_LABEL} accent={C.claude} /><Stat label="Last activity" value={fmtAgo(p.last_activity)} accent={C.claude} />
          </div>
          <ChartFrame title="Tokens over time" right={<Segmented value={b} onChange={setB} options={[{ value: 'daily', label: 'Daily' }, { value: 'weekly', label: 'Weekly' }]} />}>
            <TimeChart data={p[b] ?? []} series={[{ key: 'total', label: 'Tokens', color: C.claude, fmt: fmtNum }]} kind="bar" xKind="category" xFmt={fmtDay} yFmt={fmtNum} />
          </ChartFrame>
          <Card title="Models used">{models.length ? <ul className="text-xs space-y-1">{models.map((m) => <li key={m} className="flex gap-2"><span className="h-2 w-2 mt-1 rounded-sm" style={{ background: modelColor(m, models) }} /><span className="font-mono">{m}</span><span className="ml-auto num">{fmtNum(p.models[m])}</span></li>)}</ul> : <EmptyState />}</Card>
          <Card title="Sessions" pad={false}><SessionRows rows={p.sessions_list ?? []} /></Card>
        </div>)
      }}</Async>
    </div>
  )
}

export function SessionRows({ rows }: { rows: any[] }) {
  const nav = useNavigate()
  if (!rows.length) return <EmptyState />
  return <DataTable dense maxHeight={360} rows={rows} rowKey={(s) => s.session_id} onRowClick={(s) => nav(`/sessions/${s.session_id}`)} defaultSort={{ key: 'last', dir: 'desc' }} columns={[
    { key: 'id', header: 'Session', render: (s) => <span className="font-mono">{s.session_id.slice(0, 8)}</span> },
    { key: 'total', header: 'Tokens', align: 'right', sort: (s) => s.total, render: (s) => fmtNum(s.total) },
    { key: 'req', header: 'Requests', align: 'right', sort: (s) => s.requests, render: (s) => fmtInt(s.requests) },
    { key: 'dur', header: 'Duration', align: 'right', sort: (s) => s.duration_ms, render: (s) => fmtDuration(s.duration_ms / 1000) },
    { key: 'cost', header: 'Est. cost', align: 'right', sort: (s) => s.cost_usd, render: (s) => fmtUsd(s.cost_usd) },
    { key: 'last', header: 'Last', sort: (s) => s.last_ts, render: (s) => fmtAgo(s.last_ts) },
  ]} />
}
export default Projects
