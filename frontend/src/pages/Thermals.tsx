import { useMemo, useState } from 'react'
import { useSystem, LiveGuard } from '../sys'
import { useApi, useMinute } from '../hooks'
import { Card } from '../components/Card'
import { Stat } from '../components/Stat'
import { Bar } from '../components/Gauge'
import { Badge } from '../components/Badge'
import { DataTable } from '../components/DataTable'
import { KV, PageHeader, Segmented } from '../components/Misc'
import { NA } from '../components/NA'
import { LiveChart } from '../components/LiveChart'
import { ChartFrame, TimeChart, xFmtFor } from '../components/ChartFrame'
import { EmptyState } from '../components/States'
import { C, tempColor } from '../colors'
import { fmtPct, fmtTime } from '../format'

export const fmtC = (v: number | null | undefined) => (v == null ? 'N/A' : `${v.toFixed(0)}°C`)
const HIST = [{ key: 'cpu_temp', label: 'CPU package', fmt: fmtC, color: C.cpu }, { key: 'cpu_core_max', label: 'Hottest core', fmt: fmtC, color: '#f472b6' }, { key: 'pch_temp', label: 'PCH', fmt: fmtC, color: '#a78bfa' }, { key: 'throttle_pct', label: 'Throttled %', fmt: (v: number) => fmtPct(v), color: C.warn }]
const SPAN: Record<string, number> = { '1': 3600e3, '6': 6 * 3600e3, '24': 24 * 3600e3, '168': 168 * 3600e3 }

export function TempTile({ label, v, sub, info }: { label: string; v: number | null | undefined; sub?: React.ReactNode; info?: string }) {
  return <Stat label={label} info={info} accent={tempColor(v)} value={v == null ? <NA note="Sensor not exposed on this machine." /> : <span style={{ color: tempColor(v) }} data-testid="temp-value">{fmtC(v)}</span>} sub={sub} />
}

export function FansCard({ t }: { t: any }) {
  return (
    <Card title="Fans & package power">
      <KV k="Fan speed" v={t?.fans?.length ? t.fans.map((f: any) => `${f.label ?? f.name}: ${f.rpm} RPM`).join(', ') : null} note={t?.fans_note} />
      <div className="text-2xs text-muted pb-1" data-testid="fans-note">{t?.fans_note}</div>
      <KV k="CPU package power" v={t?.package_power_w != null ? `${Number(t.package_power_w).toFixed(1)} W` : null} note={t?.package_power_note} />
      <div className="text-2xs text-muted">{t?.package_power_note}</div>
    </Card>
  )
}

export default function Thermals() {
  const sys = useSystem()
  const t = sys.latest?.thermal
  const [h, setH] = useState('6')
  const minute = useMinute()
  const hist = useApi<any>('/api/system/history', { metrics: HIST.map((x) => x.key).join(','), from: String(minute * 60000 - SPAN[h]) }, { refreshMs: 60000 })
  const crit = useMemo(() => (t?.zones ?? []).find((z: any) => z.name === 'acpitz')?.trips?.find((x: any) => x.type === 'critical')?.temp_c ?? null, [t])
  const th = t?.throttle
  const cores: any[] = t?.cores ?? []
  return (
    <div>
      <PageHeader title="Thermals" sub="Temperatures, thermal throttling and cooling. Colours: amber ≥ 80 °C, red ≥ 90 °C. Sensors the firmware does not expose show N/A." />
      <LiveGuard stale={sys.stale}>
        {!t ? <Card><EmptyState title="Waiting for thermal data" /></Card> : (<>
          <div className="grid grid-cols-2 md:grid-cols-4 xl:grid-cols-7 gap-3 mb-3">
            <TempTile label="CPU package" v={t.cpu_package_c} sub={crit != null && t.cpu_package_c != null ? `${(crit - t.cpu_package_c).toFixed(0)}°C below ${crit}°C critical` : undefined} />
            <TempTile label="Hottest core" v={t.cpu_core_max_c} />
            <TempTile label="PCH" v={t.pch_c} />
            <TempTile label="NVMe" v={t.nvme_c} />
            <TempTile label="Wi-Fi" v={t.wifi_c} />
            <TempTile label="ACPI / chassis" v={t.acpi_c} />
            <Stat label="Throttled % of time" accent={th?.throttling ? C.warn : C.ok}
              value={th?.package_time_pct != null ? <span className={th.package_time_pct > 10 ? 'text-warn' : ''}>{fmtPct(th.package_time_pct)}</span> : <NA note="Needs ~10 s of samples." />}
              sub={th ? `core ${th.core_time_pct != null ? fmtPct(th.core_time_pct) : 'N/A'} · pkg ${th.package_per_s != null ? th.package_per_s.toFixed(0) : 'N/A'}/s${th.throttling ? ' · throttling now' : ''}` : undefined} info="Share of time the package was thermally throttled since boot (package_time_pct)." />
          </div>
          <div className="grid gap-3 xl:grid-cols-2 mb-3">
            <LiveChart title="Temperatures (live)" kind="line" yFmt={(v) => v + '°'} thresholds={crit != null ? [{ y: crit, label: `ACPI critical ${crit}°C` }] : undefined}
              series={[{ key: 'cpu_temp', label: 'Package', color: C.cpu, fmt: fmtC }, { key: 'cpu_core_max', label: 'Core max', color: '#f472b6', fmt: fmtC }, { key: 'pch_temp', label: 'PCH', color: '#a78bfa', fmt: fmtC }, { key: 'acpi_temp', label: 'ACPI', color: C.warn, fmt: fmtC }, { key: 'nvme_temp', label: 'NVMe', color: C.temp, fmt: fmtC }, { key: 'wifi_temp', label: 'Wi-Fi', color: '#60a5fa', fmt: fmtC }]} />
            <LiveChart title="Throttling (live)" sub="% of time the package was thermally throttled" kind="line" yFmt={(v) => v + '%'} yDomain={[0, 100]} series={[{ key: 'throttle_pct', label: 'Throttled %', color: C.warn, fmt: (v) => fmtPct(v) }]} />
          </div>
          <div className="grid gap-3 xl:grid-cols-3 mb-3">
            <Card title="Per-core temperature">
              {cores.length ? <div className="space-y-1.5">{cores.map((c) => <div key={c.label} className="text-2xs"><div className="flex justify-between text-muted"><span>{c.label}</span><span className="num" style={{ color: tempColor(c.temp_c) }}>{fmtC(c.temp_c)}</span></div><Bar pct={c.temp_c == null ? null : (c.temp_c / 110) * 100} color={tempColor(c.temp_c)} height={5} /></div>)}</div> : <NA note="No per-core sensors." />}
            </Card>
            <Card title="Cooling devices">
              <ul className="text-xs space-y-1">{(t.cooling ?? []).map((c: any) => <li key={c.type} className="flex justify-between gap-2"><span>{c.type}</span><span className="text-muted num">{c.type === 'Processor' ? `${c.active} of ${c.devices} active, max state ${c.max_state}` : c.active ? `active (state ${c.max_cur_state}/${c.max_state})` : 'idle'}</span></li>)}</ul>
              {!(t.cooling ?? []).length && <NA />}
            </Card>
            <Card title="CPU power policy">
              <KV k="Governor" v={t.policy?.governor} /><KV k="Energy-perf preference" v={t.policy?.epp} /><KV k="Turbo boost" v={t.policy?.turbo == null ? null : t.policy.turbo ? 'enabled' : 'disabled'} />
              <KV k="Driver" v={t.policy?.driver} /><KV k="Platform profile" v={t.policy?.platform_profile ?? null} note="Not exposed by firmware." />
            </Card>
          </div>
          <div className="grid gap-3 xl:grid-cols-3 mb-3">
            <Card title="Thermal zones" className="xl:col-span-2" pad={false}>
              <DataTable dense rows={t.zones ?? []} rowKey={(z: any) => z.name} columns={[
                { key: 'n', header: 'Zone', render: (z: any) => <span className="font-mono">{z.name}</span> },
                { key: 't', header: 'Temp', align: 'right', sort: (z: any) => z.temp_c, render: (z: any) => <span style={{ color: tempColor(z.temp_c) }}>{fmtC(z.temp_c)}</span> },
                { key: 'tr', header: 'Trip points', render: (z: any) => (z.trips?.length ? z.trips.map((x: any, i: number) => <Badge key={i} tone={x.type === 'critical' ? 'bad' : 'warn'} className="mr-1">{x.type} {x.temp_c}°C</Badge>) : <span className="text-faint">none exposed</span>) },
                { key: 'p', header: 'Policy', render: (z: any) => z.policy ?? <NA /> },
              ]} />
            </Card>
            <FansCard t={t} />
          </div>
        </>)}
      </LiveGuard>
      <ChartFrame title="History" right={<Segmented value={h} onChange={setH} options={[{ value: '1', label: '1 h' }, { value: '6', label: '6 h' }, { value: '24', label: '24 h' }, { value: '168', label: '7 d' }]} />} loading={hist.data === undefined && !hist.error} error={hist.error}>
        <div className="grid grid-cols-2 xl:grid-cols-4 gap-3 mb-3">{HIST.map((m) => { const s = hist.data?.stats?.[m.key]; const ok = s && s.max != null; return (
          <Stat key={m.key} label={m.label} value={ok ? m.fmt(s.avg) : <NA note="No samples in range." />} sub={ok ? <>min {m.fmt(s.min)} · max {m.fmt(s.max)} · peak {fmtTime(s.peak_t, { hour: '2-digit', minute: '2-digit', day: 'numeric', month: 'short' })}</> : undefined} info="Average over the range" />) })}</div>
        <TimeChart data={hist.data?.series ?? []} kind="line" xFmt={xFmtFor(SPAN[h])} yFmt={(v) => v + ''} series={HIST.slice(0, 3).map((m) => ({ key: m.key, label: m.label, color: m.color, fmt: m.fmt }))} thresholds={crit != null ? [{ y: crit, label: `critical ${crit}°C` }] : undefined} />
        <div className="mt-3"><TimeChart data={hist.data?.series ?? []} kind="area" height={120} xFmt={xFmtFor(SPAN[h])} yFmt={(v) => v + '%'} yDomain={[0, 100]} legend={false} series={[{ key: 'throttle_pct', label: 'Throttled %', color: C.warn, fmt: (v) => fmtPct(v) }]} /></div>
      </ChartFrame>
    </div>
  )
}
