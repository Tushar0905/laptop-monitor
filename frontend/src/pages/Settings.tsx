import { useEffect, useState } from 'react'
import { useApi } from '../hooks'
import { apiPut, ApiError } from '../api'
import { Card } from '../components/Card'
import { Badge, type Tone } from '../components/Badge'
import { PageHeader, Toggle } from '../components/Misc'
import { Async } from '../components/States'
import { fmtAgo } from '../format'

const NUM_FIELDS: [string, string][] = [['retention_days', 'Event retention days (0 = keep forever)'], ['sys_minute_retention_days', 'Laptop per-minute retention (days)'], ['sys_hourly_retention_days', 'Laptop hourly retention (days)'], ['proc_retention_days', 'Process history retention (days)'], ['backup_keep', 'Backups to keep'], ['spike_multiplier', 'Spike multiplier (×)'], ['model_dominance_pct', 'Model dominance alert (%)']]
const PLAN_FIELDS: [string, string][] = [['data_cap_gb', 'Monthly data cap (GB, 0 = off)'], ['data_alert_gb', 'Alert when usage reaches (GB, 0 = off)'], ['billing_day', 'Billing cycle starts on day (1-28)']]
const BOOL_FIELDS: [string, string][] = [['desktop_notifications', 'Desktop notifications'], ['collect_session_titles', 'Collect session titles']]
const srcTone = (s: string): Tone => (s === 'ok' ? 'ok' : s === 'not_configured' ? 'neutral' : s === 'stale' ? 'warn' : 'bad')

export default function Settings() {
  const q = useApi<any>('/api/settings')
  const health = useApi<any>('/api/health', undefined, { refreshMs: 15000 })
  const pricing = useApi<any>('/api/pricing')
  const [s, setS] = useState<Record<string, any>>({})
  const [rules, setRules] = useState<any[]>([])
  const [thr, setThr] = useState('')
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null)
  const [busy, setBusy] = useState(false)
  const load = (d: any) => { setS({ ...d.settings }); setRules(JSON.parse(JSON.stringify(d.alert_rules))); setThr((d.settings.alert_thresholds_pct ?? []).join(', ')) }
  useEffect(() => { if (q.data) load(q.data) }, [q.data])
  const save = async () => {
    setBusy(true); setMsg(null)
    try {
      const keys = [...NUM_FIELDS.map((f) => f[0]), ...PLAN_FIELDS.map((f) => f[0]), ...BOOL_FIELDS.map((f) => f[0]), 'timezone']
      const settings: Record<string, any> = Object.fromEntries(keys.map((k) => [k, s[k]]))
      settings.alert_thresholds_pct = thr.split(',').map((x) => Number(x.trim())).filter((x) => Number.isFinite(x) && x > 0)
      const r = await apiPut('/api/settings', { settings, alert_rules: rules })
      load(r); setMsg({ ok: true, text: r.restart_required?.length ? `Saved. Restart required for: ${r.restart_required.join(', ')}` : 'Saved.' })
    } catch (e) { setMsg({ ok: false, text: e instanceof ApiError ? e.message : String(e) }) } finally { setBusy(false) }
  }
  return (
    <div>
      <PageHeader title="Settings" right={<button className="btn btn-primary" onClick={save} disabled={busy || !q.data}>{busy ? 'Saving…' : 'Save changes'}</button>} />
      {msg && <div role="status" className={`mb-3 rounded-lg border px-3 py-2 text-xs ${msg.ok ? 'border-ok/40 bg-ok/10 text-ok' : 'border-bad/50 bg-bad/10 text-bad'}`}>{msg.text}</div>}
      <Async q={q} rows={4}>{(d) => (<div className="grid gap-3 xl:grid-cols-2">
        <Card title="General">
          <div className="space-y-2 text-xs">
            <label className="flex items-center justify-between gap-3">Timezone <input className="input w-56" value={s.timezone ?? ''} onChange={(e) => setS({ ...s, timezone: e.target.value })} placeholder="local or e.g. America/New_York" /></label>
            <div className="text-2xs text-faint -mt-1">Effective: {d.effective?.timezone}</div>
            {NUM_FIELDS.map(([k, label]) => <label key={k} className="flex items-center justify-between gap-3">{label}<input type="number" step="any" className="input w-28 text-right num" value={s[k] ?? ''} onChange={(e) => setS({ ...s, [k]: e.target.value === '' ? '' : Number(e.target.value) })} /></label>)}
            <label className="flex items-center justify-between gap-3">Usage alert thresholds (%, comma-separated)<input className="input w-40" value={thr} onChange={(e) => setThr(e.target.value)} /></label>
            {BOOL_FIELDS.map(([k, label]) => <div key={k} className="flex items-center justify-between">{label}<Toggle on={!!s[k]} onChange={(v) => setS({ ...s, [k]: v })} label={label} /></div>)}
            <div className="border-t border-line pt-2 text-2xs text-muted">Read-only (restart required to change): host <b>{d.settings.host}</b>, port <b>{d.settings.port}</b>, claude_dir <b>{d.settings.claude_dir}</b></div>
          </div>
        </Card>
        <Card title="Data plan (optional)" sub="Off by default. Set a cap to track your ISP data allowance on the Network page, in the phone app and in data-usage alerts (decimal GB, like the ISP)">
          <div className="space-y-2 text-xs">
            {PLAN_FIELDS.map(([k, label]) => <label key={k} className="flex items-center justify-between gap-3">{label}<input type="number" step={k === 'billing_day' ? 1 : 'any'} min={k === 'billing_day' ? 1 : 0} max={k === 'billing_day' ? 28 : undefined} className="input w-28 text-right num" value={s[k] ?? ''} onChange={(e) => setS({ ...s, [k]: e.target.value === '' ? '' : Number(e.target.value) })} /></label>)}
            <div className="text-2xs text-faint">Alerts fire once per cycle at the alert level and again at the cap: a laptop desktop notification and a phone notification on the app's next sync.</div>
          </div>
        </Card>
        <Card title="Alert rules" sub="Enable/disable and tune thresholds">
          <ul className="space-y-2 text-xs">{rules.map((r, i) => (
            <li key={r.rule} className="flex flex-wrap items-center gap-2 border-b border-line/40 pb-2 last:border-0">
              <Toggle on={r.enabled} onChange={(v) => setRules(rules.map((x, j) => (j === i ? { ...x, enabled: v } : x)))} label={`Enable ${r.rule}`} />
              <span className="font-mono w-36">{r.rule}</span>
              {Object.entries(r.params ?? {}).map(([k, v]) => <label key={k} className="flex items-center gap-1 text-muted">{k}<input className="input w-20 text-right num" type={typeof v === 'number' ? 'number' : 'text'} step="any" value={v as any} onChange={(e) => setRules(rules.map((x, j) => (j === i ? { ...x, params: { ...x.params, [k]: typeof v === 'number' ? Number(e.target.value) : e.target.value } } : x)))} /></label>)}
            </li>))}</ul>
        </Card>
        <Card title="Data sources" sub="From /api/health">
          <Async q={health} rows={2} h={50}>{(h) => (<ul className="space-y-1.5 text-xs">{h.sources.map((src: any) => <li key={src.id} className="flex items-center gap-2"><Badge tone={srcTone(src.status)}>{src.status}</Badge><span>{src.name}</span><span className="text-faint truncate" title={src.detail}>{src.detail}</span><span className="ml-auto text-faint whitespace-nowrap">{src.last_seen ? fmtAgo(src.last_seen) : '—'}</span></li>)}
            <li className="text-2xs text-faint pt-1">Backend v{h.version} · backfill {h.backfill?.files_done}/{h.backfill?.files_total} files · watcher {h.watcher?.mode}</li></ul>)}</Async>
        </Card>
        <Card title="Pricing" sub="Cost figures are API list-price estimates"><Async q={pricing} rows={1} h={40}>{(p) => <div className="text-xs space-y-1"><div>Pricing version: <b>{p.current?.version}</b> <span className="text-faint">(fetched {p.current?.fetched_at})</span></div><div className="text-muted">{p.current?.notes?.[0]}</div><div className="text-2xs text-faint">Source: {p.current?.source}</div></div>}</Async></Card>
      </div>)}</Async>
    </div>
  )
}
