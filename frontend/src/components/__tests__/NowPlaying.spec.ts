import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'

import { sessionInfo } from '@/api/session'
import NowPlaying from '../NowPlaying.vue'

vi.mock('@/api/providerNames', () => ({ providerName: (id: string) => id }))

enableAutoUnmount(afterEach)

let sockets: FakeSocket[] = []

class FakeSocket {
  onopen: (() => void) | null = null
  onclose: (() => void) | null = null
  onerror: (() => void) | null = null
  onmessage: ((event: { data: string }) => void) | null = null
  close = vi.fn(() => this.onclose?.())

  constructor(readonly url: string) {
    sockets.push(this)
  }

  say(items: unknown[]): void {
    this.onmessage?.({ data: JSON.stringify({ type: 'snapshot', generated_at: '', items }) })
  }
}

const track = {
  provider_id: 'spotify',
  changed_at: '2026-05-01T10:00:00Z',
  work: { media_type: 'track', title: 'Hyperballad', image: null },
  credits: [
    { creator_name: 'Björk', role: 'performer' },
    { creator_name: 'Björk', role: 'composer' },
    { creator_name: 'Nellee Hooper', credited_as: 'N. Hooper', role: 'producer' },
  ],
}

function show() {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [{ path: '/library', name: 'library', component: { template: '<p />' } }],
  })
  return mount(NowPlaying, { global: { plugins: [router] } })
}

beforeEach(() => {
  vi.useFakeTimers()
  vi.stubGlobal('WebSocket', FakeSocket)
  sessionInfo.value = { via: 'cookie', readonly: false }
})

afterEach(() => {
  sockets = []
  sessionInfo.value = undefined
  vi.unstubAllGlobals()
  vi.useRealTimers()
})

describe('now playing', () => {
  it('takes no room while nothing plays', async () => {
    const wrapper = show()
    expect(sockets.map(({ url }) => new URL(url).pathname)).toEqual(['/api/v1/ws/now-playing'])
    sockets[0]!.onopen?.()
    sockets[0]!.say([])
    await flushPromises()
    expect(wrapper.find('section').exists()).toBe(false)
  })

  it('shows what plays until it stops, naming everyone once', async () => {
    const wrapper = show()
    sockets[0]!.onopen?.()
    sockets[0]!.say([track])
    await flushPromises()

    expect(wrapper.get('.playing__title a').attributes('href')).toBe('/library?q=Hyperballad')
    expect(wrapper.text()).toContain('Björk, N. Hooper')
    expect(wrapper.text()).toContain('spotify')

    sockets[0]!.say([])
    await flushPromises()
    expect(wrapper.find('section').exists()).toBe(false)
  })

  it('does not claim to know what plays while disconnected, and connects again', async () => {
    const wrapper = show()
    sockets[0]!.onopen?.()
    sockets[0]!.say([track])
    sockets[0]!.onclose?.()
    await flushPromises()
    expect(wrapper.find('section').exists()).toBe(false)

    await vi.advanceTimersByTimeAsync(3000)
    expect(sockets).toHaveLength(2)
    sockets[1]!.onopen?.()
    sockets[1]!.say([track])
    await flushPromises()
    expect(wrapper.find('section').exists()).toBe(true)
  })

  it('ignores what it cannot read, and closes when it leaves the page', async () => {
    const wrapper = show()
    sockets[0]!.onopen?.()
    sockets[0]!.onmessage?.({ data: 'not json' })
    sockets[0]!.onmessage?.({ data: '{"type":"other"}' })
    await flushPromises()
    expect(wrapper.find('section').exists()).toBe(false)

    wrapper.unmount()
    expect(sockets[0]!.close).toHaveBeenCalledOnce()
    await vi.advanceTimersByTimeAsync(10_000)
    expect(sockets).toHaveLength(1)
  })
})
