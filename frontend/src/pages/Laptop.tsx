import { useSystem, LiveGuard } from '../sys'
import { useRing } from '../live'
import { Card } from '../components/Card'
import { Gauge } from '../components/Gauge'
import { KV, PageHeader } from '../components/Misc'
import { Async } from '../components/States'
import { Badge } from '../components/Badge'
import { V, NA } from '../components/NA'
import { LiveChart } from '../components/LiveChart'
import { C, tempColor } from '../colors'
import { Link } from 'react-router-dom'
import { fmtRateShort, fmtBytes, fmtDuration, fmtPct, fmtTime, fmtRate } from '../format'

export function Battery({ b }: { b: any }) {
  if (!b || !b.present) return <div className="text-xs text-faint">No battery detected.</div>
  const remain = b.seconds_remaining
  return (
    <div>
      <div className="flex items-center gap-3 mb-1"><div className="text-2xl font-semibold num">{b.percent != null ? `${b.percent}%` : <NA />}</div><Badge tone={b.ac_online ? 'ok' : 'warn'}>{b.status ?? 'status N/A'}{b.ac_online == null ? '' : b.ac_online ? ' · AC' : ' · on battery'}</Badge></div>
      <KV k="Power draw" v={b.power_w != null ? `${b.power_w.toFixed(1)} W` : null} />
      <KV k="Time remaining" v={remain != null ? fmtDuration(remain) : null} note="Not reported while on AC / not charging." />
      <KV k="Health (full ÷ design)" v={b.health_pct != null ? <span className={b.health_pct < 60 ? 'text-warn' : ''}>{fmtPct(b.health_pct)}</span> : null} note="full_capacity / design_capacity" />
      <KV k="Capacity" v={b.full_capacity != null && b.design_capacity != null ? `${(b.full_capacity / 1e6).toFixed(2)} / ${(b.design_capacity / 1e6).toFixed(2)} ${b.capacity_unit ?? ''} (full/design)` : null} />
      <KV k="Cycle count" v={b.cycle_count} note={b.cycle_count_note} />
      <KV k="Voltage" v={b.voltage_v != null ? `${b.voltage_v} V` : null} />
      <KV k="Model" v={[b.manufacturer, b.model, b.technology].filter(Boolean).join(' · ') || null} />
    </div>
  )
}

export default function Laptop() {
  const sys = useSystem()
  const L = sys.latest
  const root = sys.storage?.mounts?.find((m) => m.mountpoint === '/')
  const gpu = L?.gpu.devices.find((d) => d.utilization != null)
  const i = sys.info
  useRing(1)
  return (
    <div>
      <PageHeader title="Laptop Overview" sub="Hardware, battery and live utilisation. Metrics the OS does not expose show N/A (hover for why)." />
      <LiveGuard stale={sys.stale}>
        <Card className="mb-3" title="Summary gauges"><div className="flex flex-wrap justify-around gap-4">
          <Gauge label="CPU" value={L?.cpu.total} color={C.cpu} />
          <Gauge label="Memory used" value={L?.mem.percent} sub={L ? `${fmtBytes(L.mem.available)} available` : undefined} />
          <Gauge label="Swap" value={L?.mem.swap_percent} />
          <Gauge label="Disk /" value={root?.percent} warn={85} bad={95} />
          <Gauge label="GPU" value={gpu?.utilization} note="No GPU exposes utilization on this machine (see GPU page)." color={C.gpu} />
          <Gauge label="Battery" value={L?.battery?.percent} color={C.ok} warn={101} bad={101} />
        </div></Card>
        <Link to="/thermals" className="block mb-3"><Card title="Thermals" right={<span className="text-2xs text-accent">details</span>}>
          {L?.thermal ? <div className="flex flex-wrap gap-x-8 gap-y-1 text-xs">
            <span>CPU package <b className="num" style={{ color: tempColor(L.thermal.cpu_package_c) }}>{L.thermal.cpu_package_c != null ? `${L.thermal.cpu_package_c.toFixed(0)}°C` : 'N/A'}</b></span>
            <span>Hottest core <b className="num" style={{ color: tempColor(L.thermal.cpu_core_max_c) }}>{L.thermal.cpu_core_max_c != null ? `${L.thermal.cpu_core_max_c.toFixed(0)}°C` : 'N/A'}</b></span>
            <span>PCH <b className="num">{L.thermal.pch_c != null ? `${L.thermal.pch_c.toFixed(0)}°C` : 'N/A'}</b></span>
            <span>Throttled <b className="num">{L.thermal.throttle?.package_time_pct != null ? fmtPct(L.thermal.throttle.package_time_pct) : 'N/A'}</b> of time{L.thermal.throttle?.throttling ? ' · throttling now' : ''}</span>
          </div> : <NA />}
        </Card></Link>
        <div className="grid gap-3 xl:grid-cols-2 mb-3">
          <Card title="System information"><Async q={sys.rest} rows={3} h={60}>{() => i ? (<>
            <KV k="Manufacturer / model" v={[i.manufacturer, i.model].filter(Boolean).join(' · ') || null} /><KV k="Board" v={i.board} /><KV k="BIOS" v={i.bios} />
            <KV k="OS" v={i.os} /><KV k="Kernel" v={i.kernel} /><KV k="Hostname" v={i.hostname} />
            <KV k="CPU" v={i.cpu_model} /><KV k="Cores / threads" v={i.cores_physical != null ? `${i.cores_physical} / ${i.threads ?? 'N/A'}` : null} /><KV k="CPU clock range" v={i.cpu_max_mhz != null ? `${i.cpu_min_mhz ?? 'N/A'}–${i.cpu_max_mhz} MHz` : null} />
            <KV k="RAM" v={fmtBytes(i.ram_total)} /><KV k="RAM modules" v={i.ram_config ?? null} note={i.ram_config_note} />
            <KV k="GPUs" v={i.gpus?.map((g: any) => `${g.name}${g.driver ? '' : ' (no driver loaded)'}`).join('; ')} />
            <KV k="Boot time" v={i.boot_time != null ? fmtTime(i.boot_time) : null} /><KV k="Uptime" v={fmtDuration(L?.uptime_s ?? i.uptime_s)} />
          </>) : null}</Async></Card>
          <Card title="Battery"><Battery b={L?.battery} /></Card>
        </div>
        <div className="grid gap-3 xl:grid-cols-2">
          <LiveChart title="CPU & memory" kind="line" yFmt={(v) => v + '%'} yDomain={[0, 100]} series={[{ key: 'cpu', label: 'CPU', color: C.cpu, fmt: (v) => fmtPct(v) }, { key: 'mem_pct', label: 'Memory', color: C.mem, fmt: (v) => fmtPct(v) }]} />
          <LiveChart title="Network" yFmt={fmtRateShort} series={[{ key: 'net_rx', label: 'Download', color: C.rx, fmt: fmtRate }, { key: 'net_tx', label: 'Upload', color: C.tx, fmt: fmtRate }]} />
        </div>
      </LiveGuard>
    </div>
  )
}
export { V, NA }
