import { parseFilters, serializeFilters, filtersToParams, providerToApi, modelsForProvider, isFableModel, providerOf, DEFAULT_FILTERS } from '../filters'

describe('filters URL round-trip', () => {
  it('defaults serialise to an empty query', () => {
    expect(serializeFilters(DEFAULT_FILTERS).toString()).toBe('')
    expect(parseFilters(new URLSearchParams(''))).toEqual(DEFAULT_FILTERS)
  })
  it('round-trips non-default values', () => {
    const f = { provider: 'fable' as const, models: ['claude-fable-5-2'], range: 'custom' as const, from: '2026-11-01', to: '2026-11-10', project: '-home-user-example' }
    const sp = serializeFilters(f)
    expect(parseFilters(new URLSearchParams(sp.toString()))).toEqual(f)
  })
  it('preserves unrelated params and rejects junk', () => {
    expect(serializeFilters({ ...DEFAULT_FILTERS, range: '30d' }, new URLSearchParams('foo=1')).toString()).toBe('foo=1&range=30d')
    const f = parseFilters(new URLSearchParams('provider=evil&range=custom&from=nope'))
    expect(f.provider).toBe('combined'); expect(f.range).toBe('7d')
  })
})

describe('provider filter mapping', () => {
  it('maps UI provider to API value', () => {
    expect(providerToApi('combined')).toBe('all'); expect(providerToApi('claude')).toBe('claude'); expect(providerToApi('fable')).toBe('fable')
  })
  it('classifies Fable by model id', () => {
    expect(isFableModel('claude-fable-5-2')).toBe(true); expect(providerOf('claude-opus-5-5')).toBe('claude')
  })
  it('filters model lists per provider', () => {
    const m = ['claude-opus-5-5', 'claude-fable-5-2']
    expect(modelsForProvider(m, 'combined')).toEqual(m); expect(modelsForProvider(m, 'fable')).toEqual(['claude-fable-5-2']); expect(modelsForProvider(m, 'claude')).toEqual(['claude-opus-5-5'])
  })
  it('builds API params', () => {
    const now = Date.UTC(2026, 10, 23, 12)
    const p = filtersToParams({ ...DEFAULT_FILTERS, provider: 'fable', models: ['claude-opus-5-5', 'claude-fable-5-2'], range: '24h' }, now)
    expect(p).toEqual({ from: String(now - 86400_000), provider: 'fable', models: 'claude-fable-5-2' })
    expect(filtersToParams({ ...DEFAULT_FILTERS, provider: 'fable' }, now, 'claude').provider).toBe('claude')
  })
})
