import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { shallowRef } from 'vue'
import { createMemoryHistory, createRouter } from 'vue-router'

import type { SyncSnapshot } from '@/api/types'

const mocks = vi.hoisted(() => ({ health: vi.fn(), statsSummary: vi.fn(), works: vi.fn() }))
const snapshot = shallowRef<Partial<SyncSnapshot> | undefined>()

vi.mock('@/api/client', () => ({ ...mocks, toProblem: (error: Error) => ({ title: error.message }) }))
vi.mock('@/api/session', async () => ({ readonlyAccess: (await import('vue')).ref(false) }))
vi.mock('@/api/providerNames', () => ({ providerName: (id: string) => id.toUpperCase() }))
vi.mock('@/api/syncStream', () => ({ useSyncStream: () => ({ snapshot }) }))
vi.mock('@/components/NowPlaying.vue', () => ({ default: { template: '<!-- nothing -->' } }))

import Home from '../Home.vue'

enableAutoUnmount(afterEach)

const WEEK = /5.*entries logged.*4 fewer than/s
const film = { id: 'w1', media_type: 'film', media_family: 'screen', title: 'Stalker' }

function answer(...items: unknown[]) {
  return () => ({ next: vi.fn().mockResolvedValue({ items, done: false }) })
}

async function open() {
  const blank = { template: '<p />' }
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/', name: 'home', component: blank },
      { path: '/log', name: 'log', component: blank },
      { path: '/works/:id', name: 'work', component: blank },
      { path: '/creators/:id', name: 'creator', component: blank },
      { path: '/providers', name: 'providers', component: blank },
      { path: '/sync-history', name: 'sync-history', component: blank },
    ],
  })
  const wrapper = mount(Home, { global: { plugins: [router] } })
  await flushPromises()
  return wrapper
}

beforeEach(() => {
  vi.useFakeTimers({ now: new Date('2026-05-10T12:00:00Z'), toFake: ['Date'] })
  mocks.health.mockResolvedValue({ status: 'ok', providers: [{ id: 'spotify', status: 'idle' }] })
  mocks.statsSummary.mockResolvedValue({ by_period: [] })
  mocks.works.mockImplementation(answer(film))
})

afterEach(() => {
  snapshot.value = undefined
  vi.useRealTimers()
  vi.clearAllMocks()
})

describe('home', () => {
  it('counts the last seven days and compares them with the seven before', async () => {
    mocks.statsSummary.mockResolvedValue({
      by_period: [
        { period: '2026-05-03', count: 9 },
        { period: '2026-05-04', count: 2 },
        { period: '2026-05-10', count: 3 },
      ],
    })
    const wrapper = await open()

    expect(mocks.statsSummary).toHaveBeenCalledExactlyOnceWith({
      period: 'day',
      from: '2026-04-27T00:00:00Z',
      to: '2026-05-10T23:59:59.999999Z',
    })
    expect(wrapper.get('.week__sum').text()).toMatch(WEEK)
    expect(wrapper.findAll('.columns__count').map((count) => count.text())).toEqual(['2', '0', '0', '0', '0', '0', '3'])
    expect(wrapper.get('.columns li:last-child a').attributes('href')).toBe('/log?from=2026-05-10&to=2026-05-10')
  })

  it('shows the works logged last, and no claim about health', async () => {
    const wrapper = await open()
    expect(mocks.works).toHaveBeenCalledWith({ sort: 'last_logged_at', limit: 12 })
    expect(wrapper.get('.work a').attributes('href')).toBe('/works/w1')
    expect(wrapper.find('.note').exists()).toBe(false)
  })

  it('leads a new archive to its first provider', async () => {
    mocks.works.mockImplementation(answer())
    mocks.health.mockResolvedValue({ status: 'ok', providers: [{ id: 'spotify', status: 'disabled' }] })
    const wrapper = await open()

    expect(wrapper.text()).toContain('Nothing is connected yet')
    expect(wrapper.text()).not.toContain('healthy')
    expect(wrapper.get('.state a').attributes('href')).toBe('/providers')
  })

  it('says to wait once a provider is connected', async () => {
    mocks.works.mockImplementation(answer())
    expect((await open()).text()).toContain('Nothing logged yet')
  })

  it('names the providers that need attention', async () => {
    mocks.health.mockResolvedValue({
      status: 'degraded',
      providers: [{ id: 'goodreads', status: 'degraded' }, { id: 'spotify', status: 'misconfigured' }],
    })
    expect((await open()).get('.note').text()).toContain('GOODREADS, SPOTIFY need attention')
  })

  it('reads everything again when a sync finishes', async () => {
    const run = { id: 7, provider_id: 'spotify', status: 'running', progress_percent: 40 } as SyncSnapshot['runs'][number]
    snapshot.value = { runs: [run] }
    const wrapper = await open()
    expect(wrapper.get('.syncing').text()).toBe('Syncing SPOTIFY 40%')

    snapshot.value = { runs: [{ ...run, progress_percent: 80 }] }
    await flushPromises()
    expect(mocks.statsSummary).toHaveBeenCalledTimes(1)

    snapshot.value = { runs: [{ ...run, status: 'success' }] }
    await flushPromises()
    expect(wrapper.find('.syncing').exists()).toBe(false)
    expect(mocks.statsSummary).toHaveBeenCalledTimes(2)
    expect(mocks.works).toHaveBeenCalledTimes(2)
  })
})
