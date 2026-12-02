import { useEffect, useRef, useState } from 'react'
import { Smartphone, Trash2, Copy, QrCode } from 'lucide-react'
import { useApi } from '../hooks'
import { useNow } from '../live'
import { apiDelete, apiPatch, apiPost, ApiError } from '../api'
import { Card } from '../components/Card'
import { Badge } from '../components/Badge'
import { PageHeader, Toggle } from '../components/Misc'
import { Async, EmptyState } from '../components/States'
import { fmtAgo } from '../format'

interface Pair { code: string; expires_at: number; ttl_s: number; url: string | null; name: string; link: string; remote_ready: boolean; warning: string | null }
interface Device { id: number; name: string; created_at: number; last_seen: number | null; can_upload: boolean }

const fmtCountdown = (ms: number) => { const s = Math.max(0, Math.ceil(ms / 1000)); return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}` }

function LinkPhone({ onLinked, devices }: { onLinked: () => void; devices: Device[] }) {
  const [pair, setPair] = useState<Pair | null>(null)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const [copied, setCopied] = useState(false)
  const baseline = useRef<number>(0)
  const [linked, setLinked] = useState<string | null>(null)
  const now = useNow(1000)
  const left = pair ? pair.expires_at - now : 0
  const active = !!pair && left > 0

  // while a code is showing, poll for a newly linked phone
  useEffect(() => {
    if (!active) return
    const id = setInterval(onLinked, 3000)
    return () => clearInterval(id)
  }, [active, onLinked])
  useEffect(() => {
    if (pair && devices.length > baseline.current) { setLinked(devices[devices.length - 1].name); setPair(null) }
  }, [devices, pair])

  const start = async () => {
    setBusy(true); setErr(null); setLinked(null); setCopied(false)
    try { baseline.current = devices.length; setPair(await apiPost<Pair>('/api/pair/start')) }
    catch (e) { setErr(e instanceof ApiError ? e.message : String(e)) } finally { setBusy(false) }
  }
  const copy = async () => { try { await navigator.clipboard.writeText(pair!.link); setCopied(true) } catch { /* clipboard blocked */ } }

  return (
    <Card title="Link a phone" sub="Install the Laptop Monitor app and the Tailscale app on your phone (same tailnet), then scan the code. The code works once and expires in 10 minutes."
      right={<button className="btn btn-primary" onClick={start} disabled={busy}><QrCode size={13} />{pair ? 'New code' : 'Link a phone'}</button>}>
      {err && <div role="alert" className="mb-2 rounded-lg border border-bad/50 bg-bad/10 px-3 py-2 text-xs text-bad">{err}</div>}
      {linked && <div role="status" className="rounded-lg border border-ok/40 bg-ok/10 px-3 py-2 text-xs text-ok">Linked “{linked}”.</div>}
      {pair && pair.warning && <div role="status" className="mb-2 rounded-lg border border-warn/50 bg-warn/10 px-3 py-2 text-xs text-warn">{pair.warning}</div>}
      {pair && (
        <div className="flex flex-wrap items-start gap-4">
          <div className="rounded-lg bg-white p-2 shrink-0" style={{ width: 208, height: 208 }}>
            {active ? <img src={`/api/pair/qr?c=${encodeURIComponent(pair.code)}`} alt="Pairing QR code" width={192} height={192} /> : <div className="grid h-full place-items-center text-xs text-black">Expired</div>}
          </div>
          <div className="space-y-2 text-xs min-w-0">
            <div><div className="text-2xs uppercase tracking-wider text-faint">Code</div><div className="font-mono text-2xl tracking-[0.3em] num" aria-label="Pairing code">{pair.code}</div></div>
            <div><div className="text-2xs uppercase tracking-wider text-faint">Expires in</div><div className={`num text-sm ${left < 60_000 ? 'text-warn' : ''}`}>{active ? fmtCountdown(left) : 'expired'}</div></div>
            <div className="min-w-0"><div className="text-2xs uppercase tracking-wider text-faint">Laptop address</div><div className="font-mono truncate" title={pair.url ?? ''}>{pair.url ?? 'not set up'}</div></div>
            <div className="min-w-0">
              <div className="text-2xs uppercase tracking-wider text-faint">Link</div>
              <div className="flex items-center gap-2"><div className="font-mono truncate max-w-xs" title={pair.link}>{pair.link}</div><button className="btn" onClick={copy}><Copy size={12} />{copied ? 'Copied' : 'Copy'}</button></div>
            </div>
            <div className="text-2xs text-faint">No camera? In the app choose “Enter manually” and type the address and code.</div>
          </div>
        </div>
      )}
      {!pair && !linked && <div className="text-xs text-muted">Press “Link a phone” to show a one-time QR code.</div>}
    </Card>
  )
}

export default function Phones() {
  const q = useApi<{ devices: Device[]; pairing_locked_s: number }>('/api/devices', undefined, { refreshMs: 10000 })
  const [msg, setMsg] = useState<string | null>(null)
  const fail = (e: unknown) => setMsg(e instanceof ApiError ? e.message : String(e))
  const toggle = async (d: Device, v: boolean) => { try { await apiPatch(`/api/devices/${d.id}`, { can_upload: v }); q.reload() } catch (e) { fail(e) } }
  const revoke = async (d: Device) => {
    if (!window.confirm(`Revoke “${d.name}”? It will be logged out immediately and must be linked again.`)) return
    try { await apiDelete(`/api/devices/${d.id}`); q.reload() } catch (e) { fail(e) }
  }
  return (
    <div className="space-y-3">
      <PageHeader title="Phones" sub="Phones linked to this laptop. Each has its own revocable token; nothing goes through any server of ours." />
      {msg && <div role="alert" className="rounded-lg border border-bad/50 bg-bad/10 px-3 py-2 text-xs text-bad">{msg}</div>}
      {(q.data?.pairing_locked_s ?? 0) > 0 && <div role="status" className="rounded-lg border border-warn/50 bg-warn/10 px-3 py-2 text-xs text-warn">Pairing is locked for {Math.ceil((q.data!.pairing_locked_s) / 60)} more minute(s) after too many wrong codes.</div>}
      <LinkPhone onLinked={q.reload} devices={q.data?.devices ?? []} />
      <Card title="Linked phones" sub="Last seen is the most recent request from that phone">
        <Async q={q} rows={2} h={50}>{(d) => d.devices.length === 0 ? <EmptyState title="No phones linked yet" icon={<Smartphone size={18} />} hint="Use “Link a phone” above." /> : (
          <ul className="divide-y divide-line/50 text-xs">{d.devices.map((p) => (
            <li key={p.id} className="flex flex-wrap items-center gap-3 py-2">
              <Smartphone size={14} className="text-muted" />
              <div className="min-w-0 flex-1"><div className="font-medium truncate">{p.name}</div><div className="text-2xs text-faint">linked {fmtAgo(p.created_at)}</div></div>
              <Badge tone={p.last_seen ? 'ok' : 'neutral'}>{p.last_seen ? `seen ${fmtAgo(p.last_seen)}` : 'never connected'}</Badge>
              <label className="flex items-center gap-2 text-muted">Allow uploads<Toggle on={p.can_upload} onChange={(v) => toggle(p, v)} label={`Allow uploads from ${p.name}`} /></label>
              <button className="btn" onClick={() => revoke(p)} aria-label={`Revoke ${p.name}`}><Trash2 size={12} />Revoke</button>
            </li>))}</ul>)}</Async>
      </Card>
    </div>
  )
}
