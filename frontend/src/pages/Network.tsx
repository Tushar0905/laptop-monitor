import { useMemo, useState } from 'react'
import { useSystem, LiveGuard } from '../sys'
import { useApi } from '../hooks'
import { Card } from '../components/Card'
import { Stat } from '../components/Stat'
import { Badge } from '../components/Badge'
import { DataTable } from '../components/DataTable'
import { PageHeader, Toggle, Segmented } from '../components/Misc'
import { NA } from '../components/NA'
import { LiveChart } from '../components/LiveChart'
import { ChartFrame, TimeChart, xFmtFor } from '../components/ChartFrame'
import { C } from '../colors'
import { fmtRateShort, fmtBytes, fmtInt, fmtRate } from '../format'
import HomeNetwork from './netHome'

export default function Network() {
  const sys = useSystem()
  const net = sys.latest?.net
  const [all, setAll] = useState(false)
  const [h, setH] = useState('6')
  const hist = useApi<any>('/api/system/history', { metrics: 'net_rx,net_tx', from: String(Math.floor(Date.now() / 6e4) * 6e4 - Number(h) * 3600e3) }, { refreshMs: 60000 })
  const ifs = useMemo(() => (net?.interfaces ?? []).filter((i) => all || i.kind === 'physical'), [net, all])
  const hidden = (net?.interfaces.length ?? 0) - ifs.length
  return (
    <div>
      <PageHeader title="Network" sub="Home data plan, Wi-Fi, devices and this laptop's traffic. Live rates are bytes per second over 1 s." right={<label className="flex items-center gap-2 text-xs text-muted">Show loopback / virtual <Toggle on={all} onChange={setAll} label="Show loopback and virtual interfaces" /></label>} />
      <HomeNetwork />
      <LiveGuard stale={sys.stale}>
        <div className="grid grid-cols-2 lg:grid-cols-4 gap-3 mb-3">
          <Stat label="Download" value={net ? fmtRate(net.rx_bps) : '—'} accent={C.rx} />
          <Stat label="Upload" value={net ? fmtRate(net.tx_bps) : '—'} accent={C.tx} />
          <Stat label="Interfaces up" value={net ? net.interfaces.filter((i) => i.up && i.kind === 'physical').length : '—'} sub="physical" accent={C.rx} />
          <Stat label="Drops (physical)" value={net ? fmtInt(net.interfaces.filter((i) => i.kind === 'physical').reduce((a, i) => a + (i.drops ?? 0), 0)) : '—'} accent={C.warn} sub="since boot" />
        </div>
        <div className="grid gap-3 xl:grid-cols-2 mb-3">
          <LiveChart title="Throughput (live)" yFmt={fmtRateShort} series={[{ key: 'net_rx', label: 'Download', color: C.rx, fmt: fmtRate }, { key: 'net_tx', label: 'Upload', color: C.tx, fmt: fmtRate }]} />
          <ChartFrame title="Historical throughput" right={<Segmented value={h} onChange={setH} options={[{ value: '1', label: '1 h' }, { value: '6', label: '6 h' }, { value: '24', label: '24 h' }]} />} loading={hist.data === undefined && !hist.error} error={hist.error}>
            <TimeChart data={hist.data?.series ?? []} yFmt={fmtRateShort} xFmt={xFmtFor(Number(h) * 3600e3)} series={[{ key: 'net_rx', label: 'Download', color: C.rx, fmt: fmtRate }, { key: 'net_tx', label: 'Upload', color: C.tx, fmt: fmtRate }]} />
          </ChartFrame>
        </div>
        <Card title="Interfaces" sub={hidden > 0 ? `${hidden} loopback/virtual hidden` : undefined} pad={false}>
          <DataTable dense rows={ifs} rowKey={(i) => i.name} defaultSort={{ key: 'rx', dir: 'desc' }} columns={[
            { key: 'n', header: 'Interface', sort: (i) => i.name, render: (i) => <span className="font-mono">{i.name}</span> },
            { key: 'k', header: 'Kind', render: (i) => <Badge>{i.kind}</Badge> },
            { key: 's', header: 'Status', render: (i) => <Badge tone={i.up ? 'ok' : 'neutral'}>{i.up ? 'up' : 'down'}</Badge> },
            { key: 'sp', header: 'Speed', align: 'right', render: (i) => (i.speed_mbps != null ? `${i.speed_mbps} Mb/s` : <NA note="Link speed not reported (typical for Wi-Fi/virtual)." />) },
            { key: 'rx', header: 'Rx rate', align: 'right', sort: (i) => i.rx_bps, render: (i) => fmtRate(i.rx_bps) },
            { key: 'tx', header: 'Tx rate', align: 'right', sort: (i) => i.tx_bps, render: (i) => fmtRate(i.tx_bps) },
            { key: 'rt', header: 'Rx total', align: 'right', sort: (i) => i.rx_total, render: (i) => fmtBytes(i.rx_total) },
            { key: 'tt', header: 'Tx total', align: 'right', sort: (i) => i.tx_total, render: (i) => fmtBytes(i.tx_total) },
            { key: 'e', header: 'Err / drops', align: 'right', render: (i) => `${i.errors ?? 'N/A'} / ${i.drops ?? 'N/A'}` },
          ]} />
        </Card>
      </LiveGuard>
    </div>
  )
}
