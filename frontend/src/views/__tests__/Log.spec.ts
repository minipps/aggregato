import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { KeepAlive, defineComponent, h } from 'vue'
import { createMemoryHistory, createRouter, RouterView } from 'vue-router'

const mocks = vi.hoisted(() => ({ changedSince: vi.fn(() => false), entries: vi.fn(), providers: vi.fn() }))

vi.mock('@/api/client', () => mocks)

import { watchReturns } from '@/router/returning'
import Log from '../Log.vue'

/** The page as the app shows it: kept while a work is open. */
async function open(path: string) {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/log', name: 'log', component: Log },
      { path: '/providers', name: 'providers', component: { template: '<p />' } },
      { path: '/works/:id', name: 'work', component: { template: '<p>A work</p>' } },
      { path: '/creators/:id', name: 'creator', component: { template: '<p />' } },
    ],
  })
  watchReturns(router)
  await router.push(path)
  const App = defineComponent(() => () =>
    h(RouterView, null, { default: ({ Component }: { Component: never }) => h(KeepAlive, null, [h(Component)]) }))
  const wrapper = mount(App, { global: { plugins: [router] } })
  await flushPromises()
  return { router, wrapper }
}

beforeEach(() => {
  mocks.changedSince.mockReturnValue(false)
  mocks.entries.mockImplementation(() => ({ next: vi.fn().mockResolvedValue({ items: [], done: true }) }))
  mocks.providers.mockResolvedValue([
    { id: 'used', name: 'Used', enabled: true },
    { id: 'former', name: 'Former', enabled: false, last_success_at: '2026-01-01T00:00:00Z' },
    { id: 'never', name: 'Never', enabled: false, last_success_at: null },
  ])
})

afterEach(() => { vi.clearAllMocks() })

describe('log', () => {
  it('includes fractional timestamps through the end of the selected UTC day', async () => {
    const { wrapper } = await open('/log')
    await wrapper.get('#filter-from').setValue('2026-12-31')
    await wrapper.get('#filter-to').setValue('2026-12-31')
    await flushPromises()

    expect(mocks.entries).toHaveBeenLastCalledWith({
      from: '2026-12-31T00:00:00Z',
      to: '2026-12-31T23:59:59.999999Z',
    })
    expect(wrapper.text()).toContain('Date filters use UTC days.')
  })

  it('reads its filters from the address and writes them back', async () => {
    const { router, wrapper } = await open('/log?type=screen&sort=rating&q=dune')
    expect(mocks.entries).toHaveBeenCalledExactlyOnceWith({
      media_family: 'screen',
      sort: 'score',
      score_min: 0,
      q: 'dune',
    })

    await wrapper.get('#filter-type').setValue('album')
    await flushPromises()
    expect(router.currentRoute.value.fullPath).toBe('/log?q=dune&type=album&sort=rating')
    expect(mocks.entries).toHaveBeenLastCalledWith({ media_type: 'album', sort: 'score', score_min: 0, q: 'dune' })
    expect(mocks.entries).toHaveBeenCalledTimes(2)

    // Clearing keeps the order, which hides nothing.
    await wrapper.get('.bar__clear').trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.fullPath).toBe('/log?sort=rating')

    await router.push('/log')
    await flushPromises()
    expect(mocks.entries).toHaveBeenLastCalledWith({})
  })

  it('offers the providers that can have entries', async () => {
    const { wrapper } = await open('/log')
    expect(wrapper.findAll('#filter-provider option').map((option) => option.text())).toEqual(['Any', 'Used', 'Former'])
  })

  it('stays as it was for the back button, and is read again for a link or after a change', async () => {
    const { router, wrapper } = await open('/log?kind=watch')
    expect(mocks.entries).toHaveBeenCalledTimes(1)

    await router.push('/works/1')
    await flushPromises()
    expect(wrapper.text()).toBe('A work')
    router.back()
    await vi.waitFor(() => expect(wrapper.find('h1').exists()).toBe(true))
    await flushPromises()
    expect(mocks.entries).toHaveBeenCalledTimes(1)
    expect(wrapper.get<HTMLSelectElement>('#filter-kind').element.value).toBe('watch')

    await router.push('/works/1')
    await flushPromises()
    await router.push('/log?kind=watch')
    await flushPromises()
    expect(mocks.entries).toHaveBeenCalledTimes(2)

    await router.push('/works/1')
    await flushPromises()
    mocks.changedSince.mockReturnValue(true)
    router.back()
    await vi.waitFor(() => expect(mocks.entries).toHaveBeenCalledTimes(3))
  })
})
