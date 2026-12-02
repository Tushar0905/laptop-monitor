import { useSystem, LiveGuard } from '../sys'
import { Card } from '../components/Card'
import { Badge, type Tone } from '../components/Badge'
import { KV, PageHeader } from '../components/Misc'
import { V, NA } from '../components/NA'
import { LiveChart } from '../components/LiveChart'
import { EmptyState } from '../components/States'
import { DataTable } from '../components/DataTable'
import { C } from '../colors'
import { fmtBytes, fmtPct } from '../format'
import type { Gpu } from '../api'

const tone = (s: string): Tone => (s === 'ok' ? 'ok' : s === 'partial' ? 'warn' : 'neutral')

export function GpuCard({ g }: { g: Gpu }) {
  return (
    <Card title={<span className="normal-case tracking-normal text-fg text-xs">{g.name}</span>} right={<Badge tone={tone(g.status)}>{g.status}</Badge>} sub={`${g.vendor} · driver: ${g.driver ?? 'none loaded'} · ${g.slot}`}>
      {g.note && <div className="text-2xs text-muted mb-2 rounded-md bg-panel2 border border-line p-2" data-testid="gpu-note">{g.note}</div>}
      <KV k="Utilisation" v={<V v={g.utilization} f={(v) => fmtPct(v, 0)} note={g.note} />} />
      <KV k="VRAM" v={g.vram_total != null ? `${fmtBytes(g.vram_used)} / ${fmtBytes(g.vram_total)}` : null} note={g.note} />
      <KV k="Temperature" v={g.temp_c != null ? `${g.temp_c.toFixed(0)} °C` : null} note={g.note} />
      <KV k="Power" v={g.power_w != null ? `${g.power_w.toFixed(1)} W${g.power_limit_w ? ` / ${g.power_limit_w} W` : ''}` : null} note={g.note} />
      <KV k="Core clock" v={g.clock_mhz != null ? `${g.clock_mhz}${g.max_clock_mhz ? ` / ${g.max_clock_mhz}` : ''} MHz` : null} note={g.note} />
      <KV k="Memory clock" v={g.mem_clock_mhz != null ? `${g.mem_clock_mhz} MHz` : null} note={g.note} />
      <KV k="Fan" v={g.fan_pct != null ? `${g.fan_pct}%` : null} note={g.note} />
      <KV k="P-state / runtime PM" v={[g.pstate, g.runtime_pm].filter(Boolean).join(' / ') || null} note={g.note} />
      {g.source && <div className="text-2xs text-faint mt-1">source: {g.source}</div>}
    </Card>
  )
}

export default function GpuPage() {
  const sys = useSystem()
  const gpus = sys.latest?.gpu.devices ?? []
  const procs = sys.latest?.gpu.processes ?? []
  return (
    <div>
      <PageHeader title="GPU" sub="Each device reports only what its driver exposes; unavailable fields show N/A with the reason." />
      <LiveGuard stale={sys.stale}>
        {gpus.length === 0 ? <Card><EmptyState title="No GPU devices detected" /></Card> : <div className="grid gap-3 lg:grid-cols-2 mb-3">{gpus.map((g) => <GpuCard key={g.slot} g={g} />)}</div>}
        <div className="grid gap-3 xl:grid-cols-2">
          {!gpus.some((g) => g.utilization != null || g.vram_total != null) ? (
            <Card title="GPU utilisation / VRAM"><div className="py-4 text-center"><NA className="text-lg" /><ul className="text-2xs text-muted mt-2 space-y-1" data-testid="gpu-unsupported">{gpus.map((g) => <li key={g.slot}><b>{g.name}</b>: {g.note ?? 'unsupported'}</li>)}</ul></div></Card>
          ) : <LiveChart title="GPU utilisation / VRAM" kind="line" yFmt={(v) => v + '%'} yDomain={[0, 100]} series={[{ key: 'gpu_util', label: 'Utilisation', color: C.gpu, fmt: (v) => fmtPct(v) }, { key: 'gpu_mem_pct', label: 'VRAM', color: C.swap, fmt: (v) => fmtPct(v) }]} />}
          <Card title="GPU processes" pad={false}>
            {procs.length ? <DataTable dense rows={procs} rowKey={(p: any) => p.pid} columns={[{ key: 'pid', header: 'PID', render: (p: any) => p.pid }, { key: 'n', header: 'Name', render: (p: any) => p.name }, { key: 'm', header: 'GPU mem', align: 'right', render: (p: any) => fmtBytes(p.gpu_mem ?? p.used_memory) }]} /> : <EmptyState title="No GPU processes reported" hint="Per-process GPU memory needs a working NVIDIA driver." />}
          </Card>
        </div>
      </LiveGuard>
    </div>
  )
}
