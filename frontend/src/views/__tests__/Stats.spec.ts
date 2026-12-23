import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'

const mocks = vi.hoisted(() => ({ statsSummary: vi.fn(), topStats: vi.fn() }))

vi.mock('@/api/client', () => ({ ...mocks, toProblem: (error: Error) => ({ title: error.message }) }))
vi.mock('@/api/providerNames', () => ({ providerName: (id: string) => id.toUpperCase() }))

import Stats from '../Stats.vue'

enableAutoUnmount(afterEach)

const TOTAL = /^12\s+entries\s+on 1 day$/
const IN_2025 = { from: '2025-01-01T00:00:00Z', to: '2025-12-31T23:59:59.999999Z', include_subunits: false }
const IN_2026 = { from: '2026-01-01T00:00:00Z', to: '2026-12-31T23:59:59.999999Z', include_subunits: false }

function summary(byPeriod: Record<string, number>) {
  const total = Object.values(byPeriod).reduce((sum, count) => sum + count, 0)
  return {
    total_entries: total,
    by_media_type: { film: 1, track: total - 1 },
    by_provider: { spotify: total },
    by_period: Object.entries(byPeriod).map(([period, count]) => ({ period, count })),
  }
}

let years: Record<string, number>

async function open(path = '/stats') {
  const blank = { template: '<p />' }
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/stats', name: 'stats', component: Stats },
      { path: '/log', name: 'log', component: blank },
      { path: '/works/:id', name: 'work', component: blank },
      { path: '/creators/:id', name: 'creator', component: blank },
    ],
  })
  await router.push(path)
  const wrapper = mount({ template: '<RouterView />' }, { global: { plugins: [router] } })
  await flushPromises()
  return { wrapper, router }
}

beforeEach(() => {
  vi.useFakeTimers({ now: new Date('2026-05-10T12:00:00Z'), toFake: ['Date'] })
  years = { '2025': 40, '2026': 12 }
  mocks.statsSummary.mockImplementation(({ period, from }: { period: string; from?: string }) =>
    Promise.resolve(summary(period === 'year' ? years : { [`${from?.slice(0, 4)}-03-01`]: 12 })))
  mocks.topStats.mockImplementation((group: string) =>
    Promise.resolve({ group, items: [{ id: 'x1', label: `Top ${group}`, count: 5, media_type: 'film' }] }))
})

afterEach(() => {
  vi.useRealTimers()
  vi.clearAllMocks()
})

describe('stats', () => {
  it('starts with this year, everything about it alone', async () => {
    const { wrapper } = await open()

    expect(mocks.statsSummary).toHaveBeenCalledWith({ period: 'day', ...IN_2026 })
    expect(mocks.topStats.mock.calls).toEqual([['work', IN_2026], ['creator', IN_2026]])
    expect(wrapper.get('#activity-heading').text()).toBe('2026')
    expect(wrapper.get('.total').text()).toMatch(TOTAL)
    expect(wrapper.findAll('.ranked a').map((link) => link.attributes('href'))).toEqual([
      '/works/x1',
      '/creators/x1',
      '/log?from=2026-01-01&to=2026-12-31&type=track',
      '/log?from=2026-01-01&to=2026-12-31&type=film',
      '/log?from=2026-01-01&to=2026-12-31&provider=spotify',
    ])
  })

  it('goes back to the last year with entries when this one has none', async () => {
    years = { '2024': 3, '2025': 40 }
    const { wrapper, router } = await open()

    expect(wrapper.get('#activity-heading').text()).toBe('2025')
    expect(mocks.topStats).toHaveBeenLastCalledWith('creator', IN_2025)
    expect(router.currentRoute.value.fullPath).toBe('/stats')
  })

  it('keeps the chosen year in the address and applies it to everything', async () => {
    const { wrapper, router } = await open()
    await wrapper.get('#stats-year').setValue('2025')
    await flushPromises()

    expect(router.currentRoute.value.fullPath).toBe('/stats?year=2025')
    expect(mocks.statsSummary).toHaveBeenLastCalledWith({ period: 'day', ...IN_2025 })
    expect(mocks.topStats).toHaveBeenLastCalledWith('creator', IN_2025)
    expect(wrapper.get('#activity-heading').text()).toBe('2025')
  })

  it('compares the years when all of them are chosen, without counting twice', async () => {
    const { wrapper } = await open('/stats?year=all')

    expect(mocks.statsSummary).toHaveBeenCalledExactlyOnceWith({ period: 'year', include_subunits: false })
    expect(mocks.topStats).toHaveBeenCalledWith('work', { include_subunits: false })
    expect(wrapper.get('#activity-heading').text()).toBe('All years')
    const [years] = wrapper.findAll('.ranked')
    expect(years!.findAll('a').map((link) => [link.text(), link.attributes('href')])).toEqual([
      ['2026', '/stats?year=2026'],
      ['2025', '/stats?year=2025'],
    ])
  })

  it('counts parts of works on request, and lists them in the log too', async () => {
    const { wrapper } = await open()
    await wrapper.get('#filter-parts').setValue('all')
    await flushPromises()

    expect(mocks.statsSummary).toHaveBeenCalledWith({ period: 'year', include_subunits: true })
    expect(mocks.statsSummary).toHaveBeenCalledWith({ period: 'day', ...IN_2026, include_subunits: true })
    expect(wrapper.get('[data-day="2026-03-01"]').attributes('href')).toBe('/log?parts=all&from=2026-03-01&to=2026-03-01')
  })

  it('says so when there is nothing to count', async () => {
    years = {}
    expect((await open()).wrapper.text()).toContain('Nothing to count yet')
  })
})
