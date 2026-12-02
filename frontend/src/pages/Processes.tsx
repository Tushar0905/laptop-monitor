// Monitoring only: this page intentionally has NO kill / terminate / renice controls.
import { useMemo, useState } from 'react'
import { useApi, useUrlState } from '../hooks'
import { LiveGuard } from '../sys'
import { useStale } from '../live'
import { useLive } from '../live'
import { Card } from '../components/Card'
import { Badge } from '../components/Badge'
import { DataTable, type Column, type SortState } from '../components/DataTable'
import { Drawer } from '../components/Drawer'
import { PageHeader, KV } from '../components/Misc'
import { NA, V } from '../components/NA'
import { Async } from '../components/States'
import { ChartFrame, TimeChart, xFmtFor } from '../components/ChartFrame'
import { C } from '../colors'
import type { Proc } from '../api'
import { fmtBytes, fmtDuration, fmtPct, fmtRate, fmtTime } from '../format'

const PAL = ['#22d3ee', '#a78bfa', '#fb923c', '#34d399', '#60a5fa', '#f472b6', '#facc15', '#2dd4bf', '#c084fc']
export function catColor(cat: string): string { let h = 0; for (const ch of cat) h = (h * 31 + ch.charCodeAt(0)) >>> 0; return PAL[h % PAL.length] }
type View = string
const VIEWS: { v: View; label: string }[] = [{ v: 'all', label: 'All' }, { v: 'cpu5', label: 'Top 5 CPU' }, { v: 'cpu10', label: 'Top 10 CPU' }, { v: 'mem5', label: 'Top 5 memory' }, { v: 'mem10', label: 'Top 10 memory' }, { v: 'gpu5', label: 'Top 5 GPU' }, { v: 'gpu10', label: 'Top 10 GPU' }, { v: 'io5', label: 'Top 5 I/O' }, { v: 'io10', label: 'Top 10 I/O' }]
const ACC: Record<string, (p: Proc) => number | string | null> = {
  pid: (p) => p.pid, name: (p) => p.name.toLowerCase(), cpu: (p) => p.cpu, memp: (p) => p.mem_pct, rss: (p) => p.rss, started: (p) => p.started,
  run: (p) => p.running_s, io: (p) => (p.io_read_bps == null && p.io_write_bps == null ? null : (p.io_read_bps ?? 0) + (p.io_write_bps ?? 0)), gpu: (p) => p.gpu_mem,
}
const cmp = (key: string, dir: 'asc' | 'desc') => (a: Proc, b: Proc) => { const x = ACC[key](a), y = ACC[key](b); if (x == null && y == null) return 0; if (x == null) return 1; if (y == null) return -1; return (typeof x === 'number' && typeof y === 'number' ? x - y : String(x).localeCompare(String(y))) * (dir === 'asc' ? 1 : -1) }
function fmtStarted(ms: number | null): string { if (ms == null) return 'N/A'; const d = new Date(ms), n = new Date(); return d.toDateString() === n.toDateString() ? d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', hour12: false }) : d.toLocaleDateString([], { month: 'short', day: 'numeric' }) }
const CPU_TIP = 'CPU % is per core: 100% = one full core, so a multi-threaded process can exceed 100% (like top).'

function Detail({ pid, onClose }: { pid: number; onClose: () => void }) {
  const d = useApi<any>(`/api/system/processes/${pid}`, undefined, { refreshMs: 4000 })
  const name = d.data?.name
  const h = useApi<any>(name ? '/api/system/process-history' : null, { name, hours: 6 })
  return (
    <Drawer open onClose={onClose} title={<>{name ?? `PID ${pid}`} <span className="text-faint font-mono text-xs">pid {pid}</span></>} width={620}>
      <Async q={d} rows={3}>{(p) => (<>
        <div className="flex flex-wrap gap-1.5">{p.category_label && <Badge>{p.category_label}</Badge>}<Badge>{p.status}</Badge>{p.claude_session && <Badge tone="claude">Claude session {String(p.claude_session).slice(0, 8)}</Badge>}</div>
        <Card title="Command (redacted)"><pre className="text-2xs whitespace-pre-wrap break-all font-mono max-h-40 overflow-auto">{p.command_full ?? p.command}</pre></Card>
        <Card title="Overview">
          <KV k="User" v={p.user} /><KV k="Parent PID" v={p.ppid} /><KV k="Started" v={fmtTime(p.started)} /><KV k="Running" v={fmtDuration(p.running_s)} />
          <KV k="CPU (per core)" v={fmtPct(p.cpu)} /><KV k="Threads" v={p.threads} /><KV k="Open fds" v={p.num_fds} /><KV k="Nice" v={p.nice} /><KV k="Working dir" v={p.cwd} />
          <KV k="Disk I/O" v={`${fmtRate(p.io_read_bps)} read · ${fmtRate(p.io_write_bps)} write`} /><KV k="GPU memory" v={p.gpu_mem != null ? fmtBytes(p.gpu_mem) : null} note="Per-process GPU memory needs a working NVIDIA driver." />
        </Card>
        <Card title="Memory breakdown">
          {p.memory ? Object.entries(p.memory).map(([k, v]) => <KV key={k} k={k.toUpperCase()} v={fmtBytes(v as number)} />) : <NA />}
        </Card>
        <Card title={`Children (${p.children?.length ?? 0})`}>{p.children?.length ? <ul className="text-xs">{p.children.map((c: any) => <li key={c.pid}><span className="font-mono">{c.pid}</span> {c.name}</li>)}</ul> : <span className="text-xs text-faint">none</span>}</Card>
        <ChartFrame title={`History — last 6 h (${name ?? ''})`} sub="Per-minute average CPU % across processes with this name" loading={name != null && h.data === undefined && !h.error} error={h.error}>
          <TimeChart data={h.data?.series ?? []} kind="line" xFmt={xFmtFor(6 * 3600e3)} yFmt={(v) => v + '%'} legend={false} series={[{ key: 'cpu', label: 'CPU %', color: C.cpu, fmt: (v) => fmtPct(v) }]} />
          {!h.data?.series?.length && h.data && <div className="text-2xs text-faint mt-1">{h.data.note}</div>}
        </ChartFrame>
      </>)}</Async>
    </Drawer>
  )
}

export default function Processes() {
  const [sk, setSk] = useUrlState('psort', 'cpu')
  const [sd, setSd] = useUrlState('pdir', 'desc')
  const [q, setQ] = useUrlState('pq', '')
  const [cat, setCat] = useUrlState('pcat', '')
  const [view, setView] = useUrlState('pview', 'all')
  const [selS, setSelS] = useUrlState('ppid', '')
  const sel = selS ? Number(selS) : null
  const sort: SortState = { key: ACC[sk] ? sk : 'cpu', dir: sd === 'asc' ? 'asc' : 'desc' }
  const st = useStale()
  const sse = useLive((s) => s.procs)
  const topN = view === 'all' ? 0 : Number(view.replace(/\D/g, '')) || 10
  const topKind = view.replace(/\d+/g, '')
  const poll = useApi<any>('/api/system/processes', { sort: 'cpu', q: q || undefined, category: cat || undefined, limit: 1000 }, { refreshMs: 2000 })
  const sseRows: Proc[] | null = (topKind === 'cpu' || topKind === 'mem') && !q && !cat && sse ? (topKind === 'cpu' ? sse.top_cpu : sse.top_mem).slice(0, topN) : null
  const rows: Proc[] = useMemo(() => {
    if (sseRows) return sseRows
    const r: Proc[] = [...(poll.data?.processes ?? [])]
    if (topN) { r.sort(cmp(topKind === 'mem' ? 'rss' : topKind, 'desc')); return r.slice(0, topN) }
    return r.sort(cmp(sort.key, sort.dir))
  }, [sseRows, poll.data, topN, topKind, sort.key, sort.dir])
  const cats: any[] = poll.data?.categories ?? []
  const nw = 'whitespace-nowrap'
  const columns: Column<Proc>[] = [
    { key: 'pid', header: 'PID', sortKey: 'pid', className: nw, render: (p) => <span className="font-mono">{p.pid}</span> },
    { key: 'name', header: 'Name', sortKey: 'name', className: nw, render: (p) => <span className="font-medium">{p.name}</span> },
    { key: 'cat', header: 'Category', className: nw, render: (p) => (p.category ? <span className="inline-flex items-center rounded-full border px-2 py-px text-2xs whitespace-nowrap" style={{ borderColor: catColor(p.category) + '88', color: catColor(p.category), background: catColor(p.category) + '18' }}>{p.category_label ?? p.category}</span> : <span className="text-faint">—</span>) },
    { key: 'cmd', header: 'Command', className: 'max-w-[220px] 2xl:max-w-[320px]', render: (p) => <span className="block truncate text-muted font-mono text-2xs" title={p.command ?? ''}>{p.command}</span> },
    { key: 'user', header: 'User', className: nw, render: (p) => p.user ?? <NA /> },
    { key: 'cpu', header: 'CPU %', sortKey: 'cpu', align: 'right', className: nw, info: CPU_TIP, render: (p) => fmtPct(p.cpu) },
    { key: 'memp', header: 'MEM %', sortKey: 'memp', align: 'right', className: nw, render: (p) => fmtPct(p.mem_pct) },
    { key: 'rss', header: 'RAM', sortKey: 'rss', align: 'right', className: nw, render: (p) => fmtBytes(p.rss) },
    { key: 'st', header: 'State', className: nw, render: (p) => p.status },
    { key: 'started', header: 'Started', sortKey: 'started', className: nw, render: (p) => <span title={fmtTime(p.started)}>{fmtStarted(p.started)}</span> },
    { key: 'run', header: 'Running', sortKey: 'run', align: 'right', className: nw, render: (p) => fmtDuration(p.running_s) },
    { key: 'io', header: 'I/O', sortKey: 'io', align: 'right', className: nw, info: 'Disk read + write rate. Only readable for your own processes.', render: (p) => (p.io_read_bps == null && p.io_write_bps == null ? <NA note="Not readable without root" /> : fmtRate((p.io_read_bps ?? 0) + (p.io_write_bps ?? 0))) },
    { key: 'gpu', header: 'GPU', sortKey: 'gpu', align: 'right', className: nw + ' w-14', render: (p) => <V v={p.gpu_mem} f={fmtBytes} note={poll.data?.notes?.gpu} /> },
  ]
  return (
    <div>
      <PageHeader title="Processes" sub={<>Monitoring only — no process control. Commands are redacted by the backend. {poll.data ? `${poll.data.matched} of ${poll.data.total} processes matched${topN ? `, showing top ${topN}` : ''}.` : ''}</>}
        right={<input className="input w-56" placeholder="Search name, command, pid, user…" aria-label="Search processes" value={q} onChange={(e) => setQ(e.target.value)} />} />
      <div className="flex flex-wrap gap-1.5 mb-2" aria-label="Quick views">
        {VIEWS.map((v) => <button key={v.v} className="chip" aria-pressed={view === v.v} onClick={() => setView(v.v)}>{v.label}</button>)}
      </div>
      <div className="flex flex-wrap gap-1.5 mb-3" aria-label="Category filters">
        <button className="chip" aria-pressed={cat === ''} onClick={() => setCat('')}>All categories</button>
        {cats.map((c) => <button key={c.category} className="chip" aria-pressed={cat === c.category} onClick={() => setCat(cat === c.category ? '' : c.category)} title={`${c.count} processes · ${fmtPct(c.cpu)} CPU · ${fmtBytes(c.rss)}`}><span className="h-2 w-2 rounded-full" style={{ background: catColor(c.category) }} />{c.label} <span className="num text-faint">{c.count}</span></button>)}
      </div>
      <LiveGuard stale={st.stale}>
        <Card pad={false}>
          <Async q={sseRows ? ({ ...poll, data: poll.data ?? {} } as any) : poll} rows={5}>{() => (<>
            <ul className="md:hidden divide-y divide-line/50" data-testid="proc-cards">{rows.map((p) => (
              <li key={p.pid} className="px-3 py-2 text-xs cursor-pointer" onClick={() => setSelS(String(p.pid))}>
                <div className="flex items-center gap-2"><span className="font-medium truncate">{p.name}</span><span className="font-mono text-faint">{p.pid}</span>{p.category && <span className="rounded-full border px-1.5 text-2xs" style={{ borderColor: catColor(p.category) + '88', color: catColor(p.category) }}>{p.category_label ?? p.category}</span>}<span className="ml-auto num whitespace-nowrap">{fmtPct(p.cpu)}</span></div>
                <div className="flex gap-3 text-2xs text-muted num mt-0.5"><span>RAM {fmtBytes(p.rss)}</span><span>MEM {fmtPct(p.mem_pct)}</span><span>{fmtDuration(p.running_s)}</span></div>
              </li>))}</ul>
            <div className="hidden md:block">
              <DataTable dense maxHeight="calc(100vh - 300px)" rows={rows} rowKey={(p) => p.pid} columns={columns} sort={topN ? { key: topKind === 'mem' ? 'rss' : topKind, dir: 'desc' } : sort}
                onSort={(s) => { setView('all'); setSk(s.key); setSd(s.dir) }} onRowClick={(p) => setSelS(String(p.pid))} />
            </div></>)}</Async>
        </Card>
      </LiveGuard>
      {sel != null && <Detail pid={sel} onClose={() => setSelS('')} />}
    </div>
  )
}
