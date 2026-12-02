// Home network + ISP data plan (from /api/network): billing-cycle usage vs the cap, Wi-Fi / internet quality,
// laptop usage by day and by app/service, and devices on the LAN.
import { useState } from 'react'
import { useApi } from '../hooks'
import { Card } from '../components/Card'
import { Stat } from '../components/Stat'
import { Badge } from '../components/Badge'
import { DataTable } from '../components/DataTable'
import { Segmented } from '../components/Misc'
import { Async } from '../components/States'
import { TimeChart } from '../components/ChartFrame'
import { C } from '../colors'
import { fmtBytes, fmtAgo } from '../format'

/** ISPs count decimal gigabytes. */
export const gb = (bytes: number | null | undefined) => (bytes == null ? '—' : bytes >= 1e11 ? `${Math.round(bytes / 1e9).toLocaleString()} GB` : bytes >= 1e9 ? `${(bytes / 1e9).toFixed(1)} GB` : fmtBytes(bytes))
const gbn = (v: number | null | undefined) => (v == null ? '—' : v >= 100 ? `${Math.round(v).toLocaleString()} GB` : `${v.toFixed(1)} GB`)
const day = (ms: number) => new Date(ms).toLocaleDateString(undefined, { day: 'numeric', month: 'short' })
const ms = (v: number | null | undefined) => (v == null ? '—' : v < 10 ? `${v.toFixed(1)} ms` : `${Math.round(v)} ms`)
const axisGb = (v: number) => (v >= 10 ? `${Math.round(v)} GB` : v >= 1 ? `${v.toFixed(1)} GB` : `${Math.round(v * 1000)} MB`)
const DROP = new Set(['hangzhou', 'shenzhen', 'shanghai', 'beijing', 'guangdong', 'technologies', 'technology', 'digital', 'corporate', 'corporation', 'corp', 'inc', 'inc.', 'co', 'co.', 'ltd', 'ltd.', 'limited', 'electronics', 'communications', 'international', 'mobile'])
const shortVendor = (v: string) => v.split(/[ ,]+/).filter((w) => w && !DROP.has(w.toLowerCase())).slice(0, 2).join(' ') || v
const signal = (d: number | null | undefined) => (d == null ? '—' : d >= -55 ? 'Excellent' : d >= -67 ? 'Good' : d >= -75 ? 'Fair' : 'Weak')

export function DataPlan({ c }: { c: any }) {
  if (!c || !(c.cap_gb > 0)) return null   // optional feature: off until a data cap is set in Settings
  const pct = Math.min(100, (c.used_gb / c.cap_gb) * 100)
  const alertPct = (c.alert_gb / c.cap_gb) * 100
  const level = c.used_gb >= c.cap_gb ? 'bad' : c.used_gb >= c.alert_gb ? 'warn' : 'ok'
  const color = level === 'bad' ? C.bad : level === 'warn' ? C.warn : C.rx
  const daysLeft = Math.max(0, (c.end_ms - Date.now()) / 86400e3)
  const used = Math.max(1, c.used_bytes)
  const laptop = (c.laptop?.rx ?? 0) + (c.laptop?.tx ?? 0)
  const cont = (c.containers?.rx ?? 0) + (c.containers?.tx ?? 0)
  return (
    <Card title="Data plan · this billing cycle" sub={`${day(c.start_ms)} – ${day(c.end_ms - 1)} · billing day ${c.billing_day} · resets in ${daysLeft < 1 ? 'under a day' : `${Math.round(daysLeft)} days`}`}
      info="Measured on this laptop (all its traffic). Other devices' usage is only counted by the router. Decimal GB, like the ISP. Cap, alert level and billing day are in Settings."
      right={<Badge tone={level}>{level === 'ok' ? 'under alert level' : level === 'warn' ? 'past alert level' : 'cap reached'}</Badge>}>
      <div className="flex flex-wrap items-baseline gap-x-3">
        <div className="text-3xl font-semibold num" style={{ color: level === 'ok' ? undefined : color }}>{gbn(c.used_gb)}</div>
        <div className="text-sm text-muted">of {gbn(c.cap_gb)} · {gbn(Math.max(0, c.cap_gb - c.used_gb))} left</div>
      </div>
      <div className="relative mt-2 h-3 rounded-full bg-panel2 overflow-hidden" role="meter" aria-valuemin={0} aria-valuemax={c.cap_gb} aria-valuenow={c.used_gb} aria-label="Data used this cycle">
        <div className="h-full rounded-full" style={{ width: `${pct}%`, background: color }} />
        <div className="absolute top-0 bottom-0 w-0.5 bg-warn" style={{ left: `${alertPct}%` }} title={`Alert at ${gbn(c.alert_gb)}`} />
      </div>
      <div className="mt-1 text-2xs text-faint">Alert at {gbn(c.alert_gb)} (desktop + phone notification)</div>
      <div className="grid grid-cols-3 gap-3 mt-3 text-xs">
        <div><div className="text-2xs uppercase tracking-wider text-muted">Per day</div><div className="num font-semibold">{gbn(c.per_day_gb)}</div></div>
        <div><div className="text-2xs uppercase tracking-wider text-muted">Projected</div><div className="num font-semibold">{gbn(c.projected_gb)}</div></div>
        <div><div className="text-2xs uppercase tracking-wider text-muted">Measured since</div><div className="num font-semibold">{c.measured_from_ms ? day(c.measured_from_ms) : '—'}</div></div>
      </div>
      <div className="mt-3 space-y-1.5 text-xs">
        <Row label="This laptop" value={gb(laptop)} pct={(laptop / used) * 100} color={C.rx} />
        {cont > 1e8 && <Row label="  of which Docker containers" value={gb(cont)} pct={(cont / used) * 100} color={C.tx} />}
        <div className="flex justify-between text-muted"><span>Other devices</span><span>only the router counts these</span></div>
      </div>
      {c.before_tracking?.bytes > 1e9 && <div className="mt-2 text-2xs text-faint">{gb(c.before_tracking.bytes)} of the laptop's total happened before tracking started; it was spread evenly from the laptop's last boot.</div>}
    </Card>
  )
}

function Row({ label, value, pct, color }: { label: string; value: string; pct: number; color: string }) {
  return (
    <div>
      <div className="flex justify-between"><span className="whitespace-pre">{label}</span><span className="num">{value}</span></div>
      <div className="h-1.5 rounded-full bg-panel2 mt-0.5"><div className="h-full rounded-full" style={{ width: `${Math.max(1, Math.min(100, pct))}%`, background: color }} /></div>
    </div>
  )
}

export default function HomeNetwork() {
  const [days, setDays] = useState<'1' | '7' | '30'>('7')
  const q = useApi<any>('/api/network', { days }, { refreshMs: 10000 })
  return (
    <Async q={q} rows={3}>{(n) => {
      const w = n.wifi ?? {}, qu = n.quality ?? {}, c = n.cycle
      const inet = qu.gateway_loss >= 100 ? ['Router not answering', 'bad'] : qu.internet_loss >= 100 ? ['Internet down', 'bad'] : (qu.internet_loss_10m ?? 0) >= 5 ? ['Unstable', 'warn'] : qu.internet_ms != null ? ['Online', 'ok'] : ['Not checked yet', 'neutral']
      const cycleDays = (c?.days ?? []).map((d: any) => ({ t: d.day.slice(5), used: d.bytes / 1e9 }))
      const usageRows = days === '1'
        ? (n.usage?.hours ?? []).map((h: any) => ({ t: `${new Date(h.hour_ms).getHours()}h`, rx: h.rx / 1e9, tx: h.tx / 1e9 }))
        : (n.usage?.days ?? []).slice(-Number(days)).map((d: any) => ({ t: d.day.slice(5), rx: d.rx / 1e9, tx: d.tx / 1e9 }))
      const tot = days === '1' ? n.usage?.today : days === '7' ? n.usage?.week : n.usage?.month
      return (<div className="space-y-3 mb-3">
        <div className="grid gap-3 xl:grid-cols-2">
          <DataPlan c={c} />
          <Card title="Laptop: apps and services this cycle" sub="Since tracking started · TCP only (UDP/QUIC not visible)" pad={false}>
            <DataTable dense rows={c?.apps ?? []} rowKey={(a: any) => a.name} defaultSort={{ key: 'tot', dir: 'desc' }} empty="Nothing counted yet." columns={[
              { key: 'n', header: 'App / service', render: (a: any) => <span className="font-mono">{a.name}</span> },
              { key: 'rx', header: 'Down', align: 'right', sort: (a: any) => a.rx, render: (a: any) => fmtBytes(a.rx) },
              { key: 'tx', header: 'Up', align: 'right', sort: (a: any) => a.tx, render: (a: any) => fmtBytes(a.tx) },
              { key: 'tot', header: 'Total', align: 'right', sort: (a: any) => a.rx + a.tx, render: (a: any) => fmtBytes(a.rx + a.tx) },
            ]} />
          </Card>
        </div>
        <div className="grid gap-3 xl:grid-cols-2">
          <Card title="Laptop data per day this cycle" sub="Tracked hours only">
            <TimeChart kind="bar" xKind="category" height={180} data={cycleDays} yFmt={axisGb} series={[{ key: 'used', label: 'Data', color: C.rx, fmt: (v) => gbn(v) }]} />
          </Card>
          <Card title="Laptop data usage" sub={tot ? `${gb(tot.rx + tot.tx)} · ↓ ${gb(tot.rx)} · ↑ ${gb(tot.tx)}` : undefined}
            right={<Segmented value={days} onChange={setDays} label="Range" options={[{ value: '1', label: 'Today' }, { value: '7', label: '7 days' }, { value: '30', label: '30 days' }]} />}>
            <TimeChart kind="bar" stacked xKind="category" height={180} data={usageRows} yFmt={axisGb}
              series={[{ key: 'rx', label: 'Download', color: C.rx, fmt: (v) => gbn(v) }, { key: 'tx', label: 'Upload', color: C.tx, fmt: (v) => gbn(v) }]} />
          </Card>
        </div>
        <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
          <Stat label="Wi-Fi" value={w.connected ? w.ssid ?? 'hidden' : 'not on Wi-Fi'} sub={[w.band, w.channel && `ch ${w.channel}`, w.standard].filter(Boolean).join(' · ')} accent={C.rx} />
          <Stat label="Signal" value={w.signal_dbm != null ? `${w.signal_dbm} dBm` : '—'} sub={`${signal(w.signal_dbm)} · link ${w.rx_mbps ?? '—'}/${w.tx_mbps ?? '—'} Mbps`} accent={C.rx} />
          <Stat label="Internet" value={inet[0]} sub={`ping ${ms(qu.internet_ms)} · router ${ms(qu.gateway_ms)} · loss ${qu.internet_loss_10m ?? '—'}%`} accent={inet[1] === 'ok' ? C.ok : inet[1] === 'bad' ? C.bad : C.warn} />
          <Stat label="Devices online" value={n.devices?.online ?? '—'} sub={n.devices?.scanned_at ? `scanned ${fmtAgo(n.devices.scanned_at)} · ${n.devices.subnet}` : 'first scan running'} accent={C.tx} />
        </div>
        <Card title="Devices on the Wi-Fi" sub="Found by an ARP sweep every 5 min. Per-device data is only counted by the router." pad={false}>
          <DataTable dense rows={n.devices?.list ?? []} rowKey={(d: any) => d.mac} defaultSort={{ key: 'seen', dir: 'desc' }} columns={[
            { key: 's', header: '', render: (d: any) => <span style={{ color: d.online ? C.ok : 'rgb(var(--faint))' }}>●</span> },
            { key: 'n', header: 'Device', sort: (d: any) => d.hostname ?? d.vendor ?? '', render: (d: any) => d.is_self ? `This laptop (${d.hostname})` : d.is_gateway ? 'Router' : d.hostname ?? (d.vendor ? `${shortVendor(d.vendor)} device` : d.private_mac ? 'Phone / tablet / laptop' : 'Unknown') },
            { key: 'ip', header: 'IP', sort: (d: any) => (d.ip ?? '').split('.').map((x: string) => x.padStart(3, '0')).join('.'), render: (d: any) => <span className="font-mono">{d.ip}</span> },
            { key: 'v', header: 'Maker', render: (d: any) => d.vendor ?? (d.private_mac ? <span className="text-faint">private address</span> : '—') },
            { key: 'm', header: 'MAC', render: (d: any) => <span className="font-mono text-faint">{d.mac}</span> },
            { key: 'f', header: 'First seen', sort: (d: any) => d.first_seen, render: (d: any) => fmtAgo(d.first_seen) },
            { key: 'seen', header: 'Last seen', align: 'right', sort: (d: any) => (d.online ? 1e15 : d.last_seen), render: (d: any) => (d.online ? <Badge tone="ok">online</Badge> : fmtAgo(d.last_seen)) },
          ]} />
        </Card>
      </div>)
    }}</Async>
  )
}
