import { flushPromises } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'

vi.mock('@/api/client', () => ({}))

import { router } from '..'
import { reloadWhenOutdated } from '../outdated'

describe('routes', () => {
  it('names the tab after the page and explains an unknown address', async () => {
    await router.push('/settings')
    expect(document.title).toBe('Settings · Aggregato')

    await router.push('/no/such/page')
    expect(router.currentRoute.value.name).toBe('not-found')
    expect(document.title).toBe('Page not found · Aggregato')
  })

  it('keeps old links to the library working', async () => {
    await router.push('/media')
    expect(router.currentRoute.value.path).toBe('/library')
  })
})

describe('a tab left open during an upgrade', () => {
  beforeEach(() => { vi.useFakeTimers() })
  afterEach(() => {
    vi.useRealTimers()
    sessionStorage.clear()
  })

  it('loads the requested page afresh, once', async () => {
    const open = vi.fn()
    const tab = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/', component: { template: '<p />' } },
        {
          path: '/log',
          component: () => {
            window.dispatchEvent(new Event('vite:preloadError'))
            return Promise.reject(new Error('file is gone'))
          },
        },
        { path: '/broken', component: () => Promise.reject(new Error('a bug')) },
      ],
    })
    reloadWhenOutdated(tab, open)

    await tab.push('/broken').catch(() => undefined)
    expect(open).not.toHaveBeenCalled()

    await tab.push('/log?q=dune').catch(() => undefined)
    expect(open).toHaveBeenCalledExactlyOnceWith('/log?q=dune')

    // Still missing after the reload: that would repeat for ever.
    await tab.push('/log').catch(() => undefined)
    expect(open).toHaveBeenCalledTimes(1)

    vi.advanceTimersByTime(60_000)
    await tab.push('/log').catch(() => undefined)
    await flushPromises()
    expect(open).toHaveBeenCalledTimes(2)
  })
})
