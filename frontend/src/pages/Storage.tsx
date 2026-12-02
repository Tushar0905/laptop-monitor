import { useMemo, useState } from 'react'
import { useSystem, LiveGuard } from '../sys'
import { useApi } from '../hooks'
import { Card } from '../components/Card'
import { Bar } from '../components/Gauge'
import { Badge } from '../components/Badge'
import { DataTable } from '../components/DataTable'
import { PageHeader, Segmented } from '../components/Misc'
import { NA } from '../components/NA'
import { LiveChart } from '../components/LiveChart'
import { ChartFrame, TimeChart, xFmtFor } from '../components/ChartFrame'
import { C, thresholdColor } from '../colors'
import { fmtRateShort, fmtBytes, fmtPct, fmtRate } from '../format'

export default function Storage() {
  const sys = useSystem()
  const [days, setDays] = useState('7')
  const hist = useApi<any>('/api/system/storage-history', { days: Number(days) }, { refreshMs: 120000 })
  const mounts = sys.storage?.mounts ?? []
  const devs = sys.storage?.devices ?? []
  const io = sys.latest?.disk_io?.devices ?? []
  const mp = useMemo(() => [...new Set<string>((hist.data?.samples ?? []).map((s: any) => s.mountpoint))], [hist.data])
  const rows = useMemo(() => {
    const m = new Map<number, any>()
    for (const s of hist.data?.samples ?? []) { const r = m.get(s.t) ?? { t: s.t }; r[s.mountpoint] = s.total ? (s.used / s.total) * 100 : null; m.set(s.t, r) }
    return [...m.values()].sort((a, b) => a.t - b.t)
  }, [hist.data])
  const pal = [C.temp, C.mem, C.swap, C.cpu]
  return (
    <div>
      <PageHeader title="Storage" sub="Mounted filesystems highlight at ≥ 85 % full. SMART health is intentionally not queried (needs root)." />
      <LiveGuard stale={sys.stale}>
        <Card title="Mounts" className="mb-3" pad={false}>
          <DataTable dense rows={mounts} rowKey={(m) => m.mountpoint} rowClass={(m) => ((m.percent ?? 0) >= 85 ? 'bg-warn/5' : '')} columns={[
            { key: 'mp', header: 'Mount', sort: (m) => m.mountpoint, render: (m) => <div><span className="font-mono">{m.mountpoint}</span><div className="text-2xs text-faint font-mono">{m.device}</div></div> },
            { key: 'fs', header: 'FS', render: (m) => m.fstype },
            { key: 'bar', header: 'Usage', render: (m) => <div className="w-44"><Bar pct={m.percent} color={thresholdColor(m.percent, 85, 95)} /><div className="text-2xs text-muted num mt-0.5">{fmtBytes(m.used)} / {fmtBytes(m.total)} · {fmtBytes(m.free)} free</div></div> },
            { key: 'pct', header: '%', align: 'right', sort: (m) => m.percent, render: (m) => <span className={(m.percent ?? 0) >= 85 ? 'text-warn font-semibold' : ''}>{fmtPct(m.percent)}</span> },
            { key: 'flags', header: 'Flags', render: (m) => <span className="flex gap-1 flex-wrap">{m.removable && <Badge>removable</Badge>}{m.readonly && <Badge tone="warn">read-only</Badge>}{m.loop && <Badge>loop</Badge>}{(m.percent ?? 0) >= 85 && <Badge tone="warn">low space</Badge>}{m.status !== 'ok' && <Badge tone="bad">{m.status}</Badge>}</span> },
            { key: 'note', header: 'Note', render: (m) => m.note ?? <span className="text-faint">—</span> },
          ]} />
        </Card>
        <div className="grid gap-3 xl:grid-cols-2 mb-3">
          <Card title="Physical devices" pad={false}>
            <DataTable dense rows={devs} rowKey={(d) => d.name} columns={[
              { key: 'n', header: 'Device', render: (d) => <span className="font-mono">{d.name}</span> },
              { key: 'm', header: 'Model', render: (d) => [d.vendor, d.model].filter(Boolean).join(' ') || <NA /> },
              { key: 's', header: 'Size', align: 'right', render: (d) => fmtBytes(d.size) },
              { key: 't', header: 'Transport', render: (d) => <span className="flex gap-1"><Badge>{d.transport}</Badge>{d.removable && <Badge>removable</Badge>}{d.loop && <Badge>loop</Badge>}</span> },
              { key: 'p', header: 'Partitions', render: (d) => (d.partitions.length ? d.partitions.join(', ') : <span className="text-faint">—</span>) },
              { key: 'h', header: 'Health', render: (d) => (d.health ?? <NA note={d.health_note} />) },
            ]} />
          </Card>
          <Card title="Disk I/O per device (now)" pad={false}>
            <DataTable dense rows={io} rowKey={(d) => d.device} columns={[
              { key: 'd', header: 'Device', render: (d) => <span className="font-mono">{d.device}</span> },
              { key: 'r', header: 'Read', align: 'right', sort: (d) => d.read_bps, render: (d) => fmtRate(d.read_bps) },
              { key: 'w', header: 'Write', align: 'right', sort: (d) => d.write_bps, render: (d) => fmtRate(d.write_bps) },
              { key: 'b', header: 'Busy', align: 'right', sort: (d) => d.busy_pct, render: (d) => (d.busy_pct == null ? <NA /> : fmtPct(d.busy_pct)) },
              { key: 'tr', header: 'Total read', align: 'right', render: (d) => fmtBytes(d.read_total) },
              { key: 'tw', header: 'Total written', align: 'right', render: (d) => fmtBytes(d.write_total) },
            ]} />
          </Card>
        </div>
        <div className="grid gap-3 xl:grid-cols-2">
          <LiveChart title="Disk throughput (all devices)" yFmt={fmtRateShort} series={[{ key: 'disk_read', label: 'Read', color: C.diskR, fmt: fmtRate }, { key: 'disk_write', label: 'Write', color: C.diskW, fmt: fmtRate }]} />
          <ChartFrame title="Capacity history (% used)" right={<Segmented value={days} onChange={setDays} options={[{ value: '1', label: '1 d' }, { value: '7', label: '7 d' }, { value: '30', label: '30 d' }]} />} loading={hist.data === undefined && !hist.error} error={hist.error}>
            <TimeChart data={rows} kind="line" yDomain={[0, 100]} yFmt={(v) => v + '%'} xFmt={xFmtFor(Number(days) * 864e5)} thresholds={[{ y: 85, label: '85 %', color: '#fbbf24' }]} series={mp.map((k, i) => ({ key: k, label: k, color: pal[i % pal.length], fmt: (v) => fmtPct(v) }))} />
          </ChartFrame>
        </div>
      </LiveGuard>
    </div>
  )
}
