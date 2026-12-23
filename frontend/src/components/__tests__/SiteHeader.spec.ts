import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createMemoryHistory, createRouter, type RouteRecordRaw } from 'vue-router'

const { attentionMock, logoutMock, sessionMock } = vi.hoisted(() => ({
  attentionMock: vi.fn(),
  logoutMock: vi.fn(),
  sessionMock: vi.fn(),
}))

vi.mock('@/api/client', () => ({
  attention: attentionMock,
  logout: logoutMock,
  session: sessionMock,
  toProblem: () => ({ status: 0 }),
}))

import { attention, refreshAttention } from '@/api/attention'
import { readonlyAccess, sessionInfo } from '@/api/session'
import { routes } from '@/router'
import SiteHeader from '../SiteHeader.vue'

let wrapper: VueWrapper

async function show(path = '/log') {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: routes.map(({ path, name, meta }) => ({ path, name, meta, component: { template: '<p />' } }) as RouteRecordRaw),
  })
  await router.push(path)
  wrapper = mount(SiteHeader, { attachTo: document.body, global: { plugins: [router] } })
  return router
}

function links(): string[] {
  return wrapper.findAll('#manage-links a').map((link) => link.text())
}

beforeEach(() => {
  readonlyAccess.value = false
  sessionInfo.value = { via: 'cookie', readonly: false }
  attentionMock.mockResolvedValue({ providers: 1, ingest_failures: 120, resolutions: 2 })
})

afterEach(() => {
  wrapper.unmount()
  attention.value = undefined
})

describe('site header', () => {
  it('says how much waits for the operator, and where', async () => {
    await refreshAttention()
    await show()

    expect(wrapper.get('.manage__button').text()).toContain('99+ waiting for you')
    expect(links()).toEqual([
      'Providers 1 waiting for you',
      'Sync history',
      'Failed records 99+ waiting for you',
      'Matches to review 2 waiting for you',
      'Settings',
    ])
  })

  it('shows a read-only viewer no count and nothing it cannot open', async () => {
    await refreshAttention()
    readonlyAccess.value = true
    attentionMock.mockClear()
    await refreshAttention()
    await show()

    expect(attentionMock).not.toHaveBeenCalled()
    expect(links()).toEqual(['Providers', 'Sync history', 'Settings'])
    expect(wrapper.text()).toContain('Read-only')
    expect(wrapper.find('.count').exists()).toBe(false)
  })

  it('closes on Escape and gives the focus back, on a click elsewhere, and after a choice', async () => {
    const router = await show()
    const button = wrapper.get<HTMLButtonElement>('.manage__button')
    const open = () => button.attributes('aria-expanded')

    await button.trigger('click')
    expect(open()).toBe('true')
    await wrapper.get('#manage-links a').trigger('keydown', { key: 'Escape' })
    expect(open()).toBe('false')
    expect(document.activeElement).toBe(button.element)

    await button.trigger('click')
    document.body.dispatchEvent(new Event('pointerdown', { bubbles: true }))
    await flushPromises()
    expect(open()).toBe('false')

    await button.trigger('click')
    await router.push('/providers')
    await flushPromises()
    expect(open()).toBe('false')
  })

  it('marks the section a detail page belongs to', async () => {
    await show('/works/42')
    expect(wrapper.findAll('.links .current').map((link) => link.text())).toEqual(['Library'])
  })

  it('signs out, and says so when that failed', async () => {
    const router = await show()
    const button = wrapper.get('.manage__leave button')
    logoutMock.mockRejectedValueOnce(new Error('offline'))
    await button.trigger('click')
    await flushPromises()
    expect(wrapper.get('[role="alert"]').text()).toBe('Could not sign out. Try again.')
    expect(router.currentRoute.value.name).toBe('log')

    logoutMock.mockResolvedValueOnce(undefined)
    sessionMock.mockRejectedValueOnce(new Error('401'))
    await button.trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.name).toBe('login')
    expect(wrapper.find('#site-menu').exists()).toBe(false)
  })
})
