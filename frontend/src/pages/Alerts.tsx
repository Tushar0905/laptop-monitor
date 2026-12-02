import { useState } from 'react'
import { useApi, useUrlState } from '../hooks'
import { apiPost, ApiError } from '../api'
import { useStale } from '../live'
import { Card } from '../components/Card'
import { Badge, type Tone } from '../components/Badge'
import { PageHeader, Segmented } from '../components/Misc'
import { Async, EmptyState } from '../components/States'
import { fmtAgo, fmtTime } from '../format'
import { WifiOff } from 'lucide-react'

export const sevTone = (s: string): Tone => (s === 'critical' || s === 'error' ? 'bad' : s === 'warning' ? 'warn' : 'info')
const TABS = ['active', 'snoozed', 'resolved', 'dismissed'] as const

export default function Alerts() {
  const [tabS, setTabS] = useUrlState('tab', 'active')
  const tab = (TABS as readonly string[]).includes(tabS) ? (tabS as (typeof TABS)[number]) : 'active'
  const setTab = (t: string) => setTabS(t)
  const [sev, setSev] = useUrlState('severity', '')
  const [rule, setRule] = useUrlState('rule', '')
  const q = useApi<any[]>('/api/alerts', { status: tab }, { onAlert: true, refreshMs: 30000 })
  const all = useApi<any[]>('/api/alerts', undefined, { onAlert: true })
  const st = useStale()
  const [err, setErr] = useState<string | null>(null)
  const [busy, setBusy] = useState<number | null>(null)
  const act = async (id: number, kind: 'dismiss' | number) => {
    setBusy(id); setErr(null)
    try { await apiPost(`/api/alerts/${id}/${kind === 'dismiss' ? 'dismiss' : 'snooze'}`, kind === 'dismiss' ? undefined : { minutes: kind }); q.reload(); all.reload() }
    catch (e) { setErr(e instanceof ApiError ? e.message : String(e)) } finally { setBusy(null) }
  }
  const dismissRule = async () => {
    setBusy(-1); setErr(null)
    try { for (const a of (q.data ?? []).filter((x) => x.rule === rule && (!sev || x.severity === sev))) await apiPost(`/api/alerts/${a.id}/dismiss`); q.reload(); all.reload() }
    catch (e) { setErr(e instanceof ApiError ? e.message : String(e)) } finally { setBusy(null) }
  }
  const counts = (s: string) => (all.data ?? []).filter((a) => a.status === s).length
  return (
    <div>
      <PageHeader title="Alerts" sub="Rule-based alerts raised by the backend. Dismissing or snoozing only changes this dashboard's alert state." />
      {(st.conn === 'offline' || st.conn === 'reconnecting') && <div role="alert" className="mb-3 flex items-center gap-2 rounded-lg border border-bad/50 bg-bad/10 px-3 py-2 text-xs text-bad"><WifiOff size={14} /> Backend disconnected — new alerts cannot be received until the live stream reconnects.</div>}
      {err && <div role="alert" className="mb-3 rounded-lg border border-bad/50 bg-bad/10 px-3 py-2 text-xs text-bad">Action failed: {err}</div>}
      <div className="mb-3 flex flex-wrap items-center gap-2"><select className="input" aria-label="Severity" value={sev} onChange={(e) => setSev(e.target.value)}><option value="">All severities</option>{[...new Set((all.data ?? []).map((a) => a.severity))].map((s) => <option key={s}>{s}</option>)}</select><select className="input" aria-label="Rule" value={rule} onChange={(e) => setRule(e.target.value)}><option value="">All rules</option>{[...new Set((all.data ?? []).map((a) => a.rule))].map((s) => <option key={s}>{s}</option>)}</select>{rule && tab === 'active' && <button className="btn btn-primary" disabled={busy != null} onClick={dismissRule}>Dismiss all “{rule}”</button>}<Segmented value={tab} onChange={setTab} label="Alert status" options={TABS.map((t) => ({ value: t, label: <>{t[0].toUpperCase() + t.slice(1)} <span className="num text-faint">{all.data ? counts(t) : ''}</span></> }))} /></div>
      <Card pad={false}><Async q={q} rows={3}>{(all0) => { const rows = all0.filter((a) => (!sev || a.severity === sev) && (!rule || a.rule === rule)); return rows.length === 0 ? <EmptyState title={`No ${tab} alerts`} /> : (
        <ul className="divide-y divide-line/60">{rows.map((a) => (
          <li key={a.id} className="flex flex-wrap items-center gap-3 px-3.5 py-2.5 text-xs" data-testid="alert-row">
            <Badge tone={sevTone(a.severity)}>{a.severity}</Badge>
            <div className="min-w-0 flex-1"><div className="font-medium">{a.title}</div><div className="text-2xs text-faint">{a.rule} · raised {fmtAgo(a.created_at)} ({fmtTime(a.created_at)}){a.snoozed_until ? ` · snoozed until ${fmtTime(a.snoozed_until)}` : ''}</div></div>
            {(a.status === 'active' || a.status === 'snoozed') && <div className="flex items-center gap-1.5">
              <button className="btn" disabled={busy === a.id} onClick={() => act(a.id, 15)}>Snooze 15m</button>
              <button className="btn" disabled={busy === a.id} onClick={() => act(a.id, 60)}>1h</button>
              <button className="btn" disabled={busy === a.id} onClick={() => act(a.id, 1440)}>1d</button>
              <button className="btn btn-primary" disabled={busy === a.id} onClick={() => act(a.id, 'dismiss')}>Dismiss</button></div>}
          </li>))}</ul>) }}</Async></Card>
      <div className="mt-3"><Card title="Alert history" sub="All recent alerts, newest first" pad={false}>
        <Async q={all} rows={2} h={50}>{(rows) => <ul className="divide-y divide-line/50 max-h-72 overflow-auto text-xs">{rows.map((a) => <li key={a.id} className="flex items-center gap-2 px-3.5 py-1.5"><Badge tone={sevTone(a.severity)}>{a.severity}</Badge><span className="truncate">{a.title}</span><Badge>{a.status}</Badge><span className="ml-auto text-faint whitespace-nowrap">{fmtAgo(a.created_at)}</span></li>)}</ul>}</Async></Card></div>
    </div>
  )
}
