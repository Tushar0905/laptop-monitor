import { useEffect, useRef, useState, type ReactNode } from 'react'
import { Link, NavLink, Outlet, useLocation, useNavigate } from 'react-router-dom'
import { Activity, AlertTriangle, BarChart3, Bell, Boxes, Cpu, FolderKanban, Gauge as GaugeIcon, HardDrive, LayoutDashboard, ListTree, MemoryStick, Moon, Network, PanelLeftClose, PanelLeftOpen, Radio, Search, Settings as SettingsIcon, Sparkles, Sun, Timer, Laptop, Smartphone, MonitorCog, Gem, WifiOff, Layers, Thermometer } from 'lucide-react'
import { useApi, useModules } from '../hooks'
import { useLive, useStale, useNow } from '../live'
import { useTheme } from '../theme'
import { tempLevel } from '../colors'
import { useFilters, RANGES, type Provider, type RangeKey } from '../filters'
import { fmtAgo, fmtDuration } from '../format'
import { staleMessage } from '../stale'
import { Segmented } from './Misc'
import { modelsForProvider } from '../filters'

interface NavItem { to: string; label: string; icon: ReactNode; n: number; badge?: boolean }
const sz = 15
export const NAV: { group: string; items: NavItem[] }[] = [
  { group: 'AI', items: [
    { to: '/', label: 'Overview', icon: <LayoutDashboard size={sz} />, n: 1 },
    { to: '/ai-usage', label: 'AI Usage', icon: <BarChart3 size={sz} />, n: 2 },
    { to: '/claude', label: 'Claude', icon: <Sparkles size={sz} />, n: 3 },
    { to: '/fable', label: 'Fable', icon: <Gem size={sz} />, n: 4 },
    { to: '/models', label: 'Models', icon: <Boxes size={sz} />, n: 5 },
    { to: '/limits', label: 'Usage Limits', icon: <GaugeIcon size={sz} />, n: 6 },
    { to: '/live', label: 'Live Activity', icon: <Radio size={sz} />, n: 7 },
    { to: '/projects', label: 'Projects', icon: <FolderKanban size={sz} />, n: 8 },
    { to: '/sessions', label: 'Sessions', icon: <ListTree size={sz} />, n: 9 },
  ] },
  { group: 'Laptop', items: [
    { to: '/laptop', label: 'Laptop Overview', icon: <Laptop size={sz} />, n: 10 },
    { to: '/cpu', label: 'CPU', icon: <Cpu size={sz} />, n: 11 },
    { to: '/thermals', label: 'Thermals', icon: <Thermometer size={sz} />, n: 12 },
    { to: '/memory', label: 'Memory', icon: <MemoryStick size={sz} />, n: 13 },
    { to: '/storage', label: 'Storage', icon: <HardDrive size={sz} />, n: 14 },
    { to: '/gpu', label: 'GPU', icon: <MonitorCog size={sz} />, n: 15 },
    { to: '/network', label: 'Network', icon: <Network size={sz} />, n: 16 },
    { to: '/processes', label: 'Processes', icon: <Layers size={sz} />, n: 17 },
  ] },
  { group: 'System', items: [
    { to: '/analytics', label: 'Analytics', icon: <Activity size={sz} />, n: 18 },
    { to: '/alerts', label: 'Alerts', icon: <Bell size={sz} />, n: 19, badge: true },
    { to: '/phones', label: 'Phones', icon: <Smartphone size={sz} />, n: 20 },
    { to: '/settings', label: 'Settings', icon: <SettingsIcon size={sz} />, n: 21 },
  ] },
]
const AI_PATHS = ['/', '/ai-usage', '/claude', '/fable', '/models', '/projects', '/sessions']
const isAiPath = (p: string) => AI_PATHS.includes(p) || p.startsWith('/projects/') || p.startsWith('/sessions/')
const FILTER_PATHS = [...AI_PATHS, '/analytics']
const hasFilterBar = (p: string) => isAiPath(p) || p === '/analytics'
const SS_KEY = 'ccc-ai-search'
const FILTER_KEYS = ['provider', 'models', 'range', 'from', 'to', 'project']
function readSavedSearch(): string { try { return sessionStorage.getItem(SS_KEY) ?? '' } catch { return '' } }
function saveSearch(search: string) {
  try {
    const sp = new URLSearchParams(search); const keep = new URLSearchParams()
    FILTER_KEYS.forEach((k) => { const v = sp.get(k); if (v) keep.set(k, v) })
    const s = keep.toString(); sessionStorage.setItem(SS_KEY, s ? `?${s}` : '')
  } catch { /* storage blocked */ }
}
void FILTER_PATHS

function Sidebar({ collapsed, toggle }: { collapsed: boolean; toggle: () => void }) {
  const loc = useLocation()
  const alertV = useLive((s) => s.alertV)
  const alerts = useApi<any[]>('/api/alerts', { status: 'active' }, { onAlert: true, refreshMs: 30000 })
  const count = alerts.data?.length ?? 0
  const claudeOn = useModules().data?.claude !== false   // optional Claude module: hide its pages when the API says it is off
  const nav = NAV.filter((g) => claudeOn || g.group !== 'AI').map((g) => ({ ...g, items: g.items.filter((it) => claudeOn || it.to !== '/analytics') }))
  void alertV
  return (
    <aside className={`shrink-0 border-r border-line bg-panel/80 backdrop-blur flex flex-col transition-[width] duration-200 ${collapsed ? 'w-[52px]' : 'w-[216px]'}`} aria-label="Primary navigation">
      <div className="flex items-center gap-2 px-3 h-12 border-b border-line">
        <div className="h-6 w-6 rounded-md bg-gradient-to-br from-claude to-fable grid place-items-center shrink-0"><Timer size={13} className="text-black" /></div>
        {!collapsed && <div className="leading-tight min-w-0"><div className="text-xs font-semibold truncate">Laptop Monitor</div><div className="text-2xs text-faint truncate">Local &amp; private</div></div>}
      </div>
      <nav className="flex-1 overflow-y-auto py-2">
        {nav.map((g) => (
          <div key={g.group} className="mb-2">
            {!collapsed && <div className="px-4 pb-1 pt-1 text-2xs uppercase tracking-wider text-faint">{g.group}</div>}
            {collapsed && <div className="mx-3 my-1 border-t border-line/60" />}
            {g.items.map((it) => (
              <NavLink key={it.to} to={{ pathname: it.to, search: isAiPath(it.to) ? (isAiPath(loc.pathname) ? loc.search : readSavedSearch()) : '' }} end={it.to === '/'} title={`${it.n}. ${it.label}`}
                className={({ isActive }) => `relative mx-1.5 flex items-center gap-2.5 rounded-md px-2.5 py-1.5 text-xs transition-colors ${isActive ? 'bg-accent/15 text-fg' : 'text-muted hover:bg-panel2 hover:text-fg'}`}>
                {({ isActive }) => (<>
                  {isActive && <span className="absolute left-0 top-1.5 bottom-1.5 w-[2px] rounded bg-accent" />}
                  <span className="shrink-0">{it.icon}</span>
                  {!collapsed && <span className="truncate flex-1"><span className="text-faint num mr-1.5 text-2xs">{it.n}</span>{it.label}</span>}
                  {it.badge && count > 0 && <span className={`rounded-full bg-bad/20 text-bad text-2xs px-1.5 num ${collapsed ? 'absolute -top-0.5 -right-0.5 px-1' : ''}`} aria-label={`${count} active alerts`}>{count}</span>}
                </>)}
              </NavLink>
            ))}
          </div>
        ))}
      </nav>
      <button className="m-2 btn justify-center" onClick={toggle} aria-label={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}>{collapsed ? <PanelLeftOpen size={14} /> : <><PanelLeftClose size={14} /> Collapse</>}</button>
    </aside>
  )
}

export function LiveIndicator() {
  const st = useStale()
  const now = st.now
  const label = st.conn === 'connecting' ? 'Connecting' : st.stale ? (st.conn === 'offline' ? 'Offline' : st.conn === 'reconnecting' ? 'Reconnecting' : 'Stale') : 'Live'
  const col = st.conn === 'connecting' ? 'bg-muted' : st.stale ? (st.conn === 'reconnecting' ? 'bg-warn' : 'bg-bad') : 'bg-ok'
  const tone = st.conn === 'connecting' ? 'text-muted' : st.stale ? (st.conn === 'reconnecting' ? 'text-warn' : 'text-bad') : 'text-ok'
  return (
    <span className={`inline-flex items-center gap-1.5 text-xs ${tone}`} role="status" aria-live="polite" data-testid="live-indicator" title={staleMessage(st) || 'Receiving live samples'}>
      <span className={`h-2 w-2 rounded-full ${col} ${!st.stale && st.conn === 'connected' ? 'pulse-dot' : ''}`} />
      <span className="font-medium">{label}</span>
      <span className="text-faint num">· updated {st.lastSystemAt ? fmtAgo(st.lastSystemAt, now) : '—'}</span>
    </span>
  )
}

export function HealthDot() {
  const h = useApi<any>('/api/health', undefined, { refreshMs: 15000 })
  const d = h.data
  const bad = h.error || (d && d.status !== 'ok')
  const warnSrc = d?.sources?.some((s: any) => s?.status && !['ok', 'not_configured'].includes(s.status))
  const tone = bad ? 'bg-bad' : warnSrc ? 'bg-warn' : d ? 'bg-ok' : 'bg-muted'
  return <Link to="/settings" className="inline-flex items-center gap-1.5 text-xs text-muted hover:text-fg" title={bad ? 'Backend unhealthy or unreachable' : warnSrc ? 'Some data sources need attention' : 'Backend healthy'}><span className={`h-2 w-2 rounded-full ${tone}`} />{bad ? 'Unhealthy' : warnSrc ? 'Degraded' : d ? 'Healthy' : '…'}</Link>
}

export function TempChip() {
  const t = useLive((s) => s.system?.thermal?.cpu_package_c)
  const st = useStale()
  const lvl = tempLevel(t)
  const cls = st.stale || lvl === 'na' ? 'text-faint' : lvl === 'bad' ? 'text-bad' : lvl === 'warn' ? 'text-warn' : 'text-muted'
  return <Link to="/thermals" className={`inline-flex items-center gap-1 text-xs hover:text-fg ${cls}`} title={t == null ? 'CPU package temperature: N/A' : `CPU package ${t.toFixed(0)} °C${st.stale ? ' (stale)' : ''} — open Thermals`} data-testid="temp-chip"><Thermometer size={13} /><span className="num hidden sm:inline">{t == null ? 'N/A' : `${t.toFixed(0)} °C`}</span></Link>
}

function Uptime() {
  const sys = useLive((s) => s.system)
  const [boot, setBoot] = useState<number | null>(null)
  const snap = useApi<any>('/api/system', undefined, { refreshMs: 60000 })
  useEffect(() => { if (snap.data?.info?.boot_time) setBoot(snap.data.info.boot_time) }, [snap.data])
  const now = useNow(30000)
  const up = sys?.uptime_s ?? (boot ? (now - boot) / 1000 : null)
  return <span className="text-xs text-muted hidden lg:inline" title="Laptop uptime">up {fmtDuration(up)}</span>
}

function FilterBar({ hideRange }: { hideRange?: boolean }) {
  const loc = useLocation()
  const forced: Provider | undefined = loc.pathname === '/claude' ? 'claude' : loc.pathname === '/fable' ? 'fable' : undefined
  const { filters, setFilters, effectiveProvider } = useFilters(forced)
  const models = useApi<any[]>('/api/models', { from: '2020-01-01' })
  const projects = useApi<any[]>('/api/projects', { from: '2020-01-01' })
  const modelOpts = modelsForProvider((models.data ?? []).map((m) => m.model), effectiveProvider)
  const sel = 'input max-w-[150px]'
  return (
    <div className="flex flex-wrap items-center gap-2" aria-label="Global AI filters">
      <Segmented label="Provider" value={effectiveProvider} onChange={(v) => !forced && setFilters({ provider: v, models: [] })}
        options={[{ value: 'combined', label: 'Combined' }, { value: 'claude', label: 'Claude' }, { value: 'fable', label: 'Fable' }]} />
      <details className="relative">
        <summary className="input cursor-pointer list-none select-none whitespace-nowrap" aria-label="Model filter">{filters.models.length ? `${filters.models.length} model${filters.models.length > 1 ? 's' : ''}` : 'All models'} ▾</summary>
        <div className="absolute z-40 mt-1 w-64 max-h-72 overflow-auto card p-1.5 shadow-2xl text-xs">
          <button className="btn mb-1" onClick={() => setFilters({ models: [] })}>Clear</button>
          {modelOpts.map((m) => <label key={m} className="flex items-center gap-2 px-1.5 py-1 hover:bg-panel2 rounded cursor-pointer"><input type="checkbox" checked={filters.models.includes(m)} onChange={() => setFilters({ models: filters.models.includes(m) ? filters.models.filter((x) => x !== m) : [...filters.models, m] })} /><span className="font-mono text-2xs">{m}</span></label>)}
        </div>
      </details>
      {!hideRange && <Segmented<RangeKey> label="Range" value={filters.range} onChange={(r) => setFilters({ range: r })} options={RANGES.map((r) => ({ value: r.key, label: r.label }))} />}
      {!hideRange && filters.range === 'custom' && (<>
        <input type="date" className="input" aria-label="From date" value={filters.from} onChange={(e) => setFilters({ from: e.target.value })} />
        <input type="date" className="input" aria-label="To date" value={filters.to} onChange={(e) => setFilters({ to: e.target.value })} />
      </>)}
      <select className={sel} aria-label="Project" value={filters.project} onChange={(e) => setFilters({ project: e.target.value })}>
        <option value="">All projects</option>{(projects.data ?? []).map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
      </select>
    </div>
  )
}

function SearchBox() {
  const [q, setQ] = useState('')
  const [open, setOpen] = useState(false)
  const [dq, setDq] = useState('')
  const nav = useNavigate()
  const { setFilters } = useFilters()
  const ref = useRef<HTMLDivElement>(null)
  useEffect(() => { const id = setTimeout(() => setDq(q.trim()), 250); return () => clearTimeout(id) }, [q])
  useEffect(() => { const h = (e: MouseEvent) => { if (!ref.current?.contains(e.target as Node)) setOpen(false) }; document.addEventListener('mousedown', h); return () => document.removeEventListener('mousedown', h) }, [])
  const r = useApi<any>(dq.length >= 2 ? '/api/search' : null, { q: dq })
  const go = (to: string) => { setOpen(false); setQ(''); nav(to) }
  const d = r.data
  const none = d && !d.sessions?.length && !d.projects?.length && !d.models?.length && !d.dates?.length
  return (
    <div className="relative" ref={ref}>
      <div className="relative"><Search size={13} className="absolute left-2 top-1.5 text-faint" />
        <input className="input !pl-7 w-44 xl:w-60" placeholder="Search sessions, projects…" aria-label="Search" value={q} onChange={(e) => { setQ(e.target.value); setOpen(true) }} onFocus={() => setOpen(true)} /></div>
      {open && dq.length >= 2 && (
        <div className="absolute right-0 mt-1 w-80 max-h-96 overflow-auto card p-1 z-40 shadow-2xl text-xs">
          {r.error && <div className="p-2 text-bad">{r.error.message}</div>}
          {!d && !r.error && <div className="p-2 text-muted">Searching…</div>}
          {none && <div className="p-2 text-muted">No matches</div>}
          {d?.projects?.map((p: any) => <button key={p.id} className="block w-full text-left rounded px-2 py-1 hover:bg-panel2" onClick={() => go(`/projects/${encodeURIComponent(p.id)}`)}>Project <b>{p.name}</b> <span className="text-faint">{p.display_path}</span></button>)}
          {d?.models?.map((m: any) => <button key={m.model} className="block w-full text-left rounded px-2 py-1 hover:bg-panel2" onClick={() => { setFilters({ models: [m.model] }); go('/ai-usage?models=' + encodeURIComponent(m.model)) }}>Model <b>{m.display_name}</b> <span className="text-faint">{m.model}</span></button>)}
          {d?.dates?.map((x: any) => <button key={x.date} className="block w-full text-left rounded px-2 py-1 hover:bg-panel2" onClick={() => go(`/ai-usage?range=custom&from=${x.date}&to=${x.date}`)}>Day <b>{x.date}</b> <span className="text-faint">{x.requests} requests</span></button>)}
          {d?.sessions?.map((s: any) => <button key={s.session_id} className="block w-full text-left rounded px-2 py-1 hover:bg-panel2" onClick={() => go(`/sessions/${s.session_id}`)}>Session <span className="font-mono">{s.session_id.slice(0, 8)}</span> <span className="text-faint">{s.project_name} · {fmtAgo(s.last_ts)}</span></button>)}
        </div>
      )}
    </div>
  )
}

export function StaleBanner() {
  const st = useStale()
  if (!st.stale && st.conn !== 'offline') return null
  const offline = st.conn === 'offline' || st.conn === 'reconnecting'
  return (
    <div role="alert" className={`flex items-center gap-2 rounded-lg border px-3 py-2 text-xs mb-3 ${offline ? 'border-bad/50 bg-bad/10 text-bad' : 'border-warn/50 bg-warn/10 text-warn'}`} data-testid="stale-banner">
      {offline ? <WifiOff size={14} /> : <AlertTriangle size={14} />}
      <span>{offline ? 'Backend disconnected — live values are stale and the page is retrying.' : staleMessage(st)}{st.lastSystemAt ? ` Last live sample ${fmtAgo(st.lastSystemAt, st.now)}.` : ''}</span>
    </div>
  )
}

export default function Layout() {
  const { theme, toggle } = useTheme()
  const loc = useLocation()
  const [collapsed, setCollapsed] = useState(() => { try { const s = localStorage.getItem('ccc-sidebar'); if (s) return s === '1' } catch { /* */ } return typeof window !== 'undefined' && window.innerWidth < 1100 })
  const setC = () => setCollapsed((c) => { try { localStorage.setItem('ccc-sidebar', c ? '0' : '1') } catch { /* */ } return !c })
  useEffect(() => { const h = () => { if (window.innerWidth < 900) setCollapsed(true) }; window.addEventListener('resize', h); return () => window.removeEventListener('resize', h) }, [])
  const ai = hasFilterBar(loc.pathname)
  const [showF, setShowF] = useState(false)
  useEffect(() => { if (isAiPath(loc.pathname)) saveSearch(loc.search) }, [loc.pathname, loc.search])
  return (
    <div className="flex h-full">
      <Sidebar collapsed={collapsed} toggle={setC} />
      <div className="flex-1 min-w-0 flex flex-col">
        <header className="shrink-0 border-b border-line bg-panel/70 backdrop-blur px-4 py-2 flex flex-wrap items-center gap-x-4 gap-y-2">
          <HealthDot /><TempChip /><LiveIndicator /><Uptime />
          <div className="flex-1 min-w-[8px]" />
          {ai && <button className="btn md:hidden" aria-expanded={showF} onClick={() => setShowF((v) => !v)}>Filters</button>}
          <SearchBox />
          <button className="btn" onClick={toggle} aria-label="Toggle light/dark theme" title="Toggle theme">{theme === 'dark' ? <Sun size={13} /> : <Moon size={13} />}</button>
        </header>
        {ai && <div className={`shrink-0 border-b border-line bg-panel/50 px-4 py-1.5 ${showF ? '' : 'hidden'} md:block`} data-testid="filter-row"><FilterBar hideRange={loc.pathname === '/analytics'} />{loc.pathname === '/analytics' && <span className="text-2xs text-faint ml-2">Provider / model / project apply to the AI section; the range is set on the page.</span>}</div>}
        <main className="flex-1 overflow-y-auto p-4"><div className="mx-auto max-w-[1500px]"><StaleBanner /><Outlet /></div></main>
      </div>
    </div>
  )
}
