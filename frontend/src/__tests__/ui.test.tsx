import { render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { NA, V } from '../components/NA'
import { GpuCard } from '../pages/Gpu'
import Processes from '../pages/Processes'
import sample from '../__fixtures__/SYNTHETIC_sample_system_processes.json'
import latest from '../__fixtures__/SYNTHETIC_sample_system_latest.json'

describe('N/A rendering for null metrics', () => {
  it('renders N/A with the note as tooltip, never zero', () => {
    render(<V v={null} note="driver not loaded" />)
    const el = screen.getByTestId('na')
    expect(el).toHaveTextContent('N/A'); expect(el).toHaveAttribute('title', 'driver not loaded')
  })
  it('renders values when present, including a real zero', () => {
    render(<V v={0} f={(n) => `${n}%`} />)
    expect(screen.getByText('0%')).toBeInTheDocument()
    expect(screen.queryByTestId('na')).toBeNull()
  })
  it('GPU card shows N/A for unavailable NVIDIA metrics and the backend note', () => {
    const nv = (latest as any).gpu.devices[1]
    render(<GpuCard g={nv} />)
    expect(screen.getAllByTestId('na').length).toBeGreaterThanOrEqual(6)
    expect(screen.getByTestId('gpu-note')).toHaveTextContent('driver not loaded')
    expect(screen.queryByText('0%')).toBeNull()
  })
  it('NA standalone', () => { render(<NA />); expect(screen.getByTestId('na')).toBeInTheDocument() })
})

describe('Processes page is monitoring-only', () => {
  it('renders sample rows and offers no kill/terminate/renice controls', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify(sample), { status: 200 })))
    const { container } = render(<MemoryRouter><Processes /></MemoryRouter>)
    await waitFor(() => expect(screen.getAllByText('java').length).toBeGreaterThan(0))
    const controls = [...container.querySelectorAll('button, a, [role="button"], input')].map((e) => `${e.textContent} ${e.getAttribute('aria-label') ?? ''} ${e.getAttribute('title') ?? ''}`).join(' | ')
    expect(controls).not.toMatch(/kill|terminate|renice|signal|sigterm|sigkill|stop process|end task/i)
    expect(container.textContent).toMatch(/Monitoring only/)
    vi.unstubAllGlobals()
  })
})

import { LimitWindow } from '../pages/Limits'
describe('limit windows', () => {
  const base = { window: 'five_hour', used_pct: 42, source: 'statusline', accuracy: 'actual', note: 'n' }
  it('current windows get a bar', () => {
    render(<LimitWindow w={{ ...base, status: 'current', resets_at_ms: Date.now() + 3600e3 }} />)
    expect(screen.getByRole('progressbar')).toBeInTheDocument()
  })
  it('expired windows show last-known value greyed, with no bar', () => {
    render(<LimitWindow w={{ ...base, status: 'expired', last_verified_at: Date.now() - 7200e3 }} />)
    expect(screen.getByTestId('limit-expired')).toHaveTextContent(/Expired — last known 42%/)
    expect(screen.queryByRole('progressbar')).toBeNull()
  })
})

import { tempColor, tempLevel, C } from '../colors'
import { FansCard } from '../pages/Thermals'
describe('thermals', () => {
  it('colours temperatures by threshold', () => {
    expect(tempLevel(95)).toBe('bad'); expect(tempLevel(90)).toBe('bad'); expect(tempLevel(85)).toBe('warn'); expect(tempLevel(80)).toBe('warn'); expect(tempLevel(79.9)).toBe('ok'); expect(tempLevel(null)).toBe('na')
    expect(tempColor(95)).toBe(C.bad); expect(tempColor(82)).toBe(C.warn); expect(tempColor(40)).toBe(C.ok)
  })
  it('fans and package power render N/A with backend notes', () => {
    render(<FansCard t={{ fans: [], fans_note: 'Fan speed is not exposed', package_power_w: null, package_power_note: 'RAPL needs root' }} />)
    expect(screen.getAllByTestId('na').length).toBe(2)
    expect(screen.getByTestId('fans-note')).toHaveTextContent('not exposed')
    expect(screen.getByText('RAPL needs root')).toBeInTheDocument()
  })
})
