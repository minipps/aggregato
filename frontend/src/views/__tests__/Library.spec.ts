import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { createMemoryHistory, createRouter, type RouteRecordRaw } from 'vue-router'

const mocks = vi.hoisted(() => ({ changedSince: vi.fn(() => false), creators: vi.fn(), works: vi.fn() }))

vi.mock('@/api/client', () => mocks)

import Creators from '../Creators.vue'
import Library from '../Library.vue'

async function open(path: string) {
  const blank = { template: '<p />' }
  const routes: RouteRecordRaw[] = [
    { path: '/library', name: 'library', component: Library },
    { path: '/creators', name: 'creators', component: Creators },
    { path: '/works/:id', name: 'work', component: blank },
    { path: '/creators/:id', name: 'creator', component: blank },
    { path: '/providers', name: 'providers', component: blank },
  ]
  const router = createRouter({ history: createMemoryHistory(), routes })
  await router.push(path)
  const wrapper = mount({ template: '<RouterView />' }, { global: { plugins: [router] } })
  await flushPromises()
  return wrapper
}

function answer(...items: unknown[]) {
  return () => ({ next: vi.fn().mockResolvedValue({ items, done: true }) })
}

afterEach(() => { vi.clearAllMocks() })

describe('library', () => {
  it('shows each work with a link, its makers, year, and rating', async () => {
    mocks.works.mockImplementation(answer({
      id: 'w1',
      media_type: 'film',
      media_family: 'screen',
      title: 'Cléo from 5 to 7',
      release_year: 1962,
      creators: [{ id: 'c1', name: 'Agnès Varda' }],
      rating: { raw: 9, scale_id: 'ten', scale_max: 10, normalized: 89 },
    }))
    const wrapper = await open('/library')

    expect(mocks.works).toHaveBeenCalledExactlyOnceWith({ sort: 'last_logged_at', limit: 60 })
    expect(wrapper.findAll('.work a').map((link) => link.attributes('href'))).toEqual(['/works/w1', '/creators/c1'])
    expect(wrapper.get('.work__meta').text()).toContain('1962')
    expect(wrapper.get('.work__meta').text()).toContain('9')
  })

  it('asks for the chosen order and type', async () => {
    mocks.works.mockImplementation(answer())
    const wrapper = await open('/library')
    expect(wrapper.text()).toContain('The library is empty')

    await wrapper.get('#filter-sort').setValue('title')
    await wrapper.get('#filter-type').setValue('audio')
    await flushPromises()
    expect(mocks.works).toHaveBeenLastCalledWith({ sort: 'title', media_family: 'audio', limit: 60 })
    expect(wrapper.text()).toContain('No works match')
  })
})

describe('creators', () => {
  it('lists the most logged first, with what they are known for', async () => {
    mocks.creators.mockImplementation(answer({
      id: 'c1',
      kind: 'person',
      name: 'Agnès Varda',
      families: ['screen', 'print'],
      logged_count: 1,
    }))
    const wrapper = await open('/creators?q=varda')

    expect(mocks.creators).toHaveBeenCalledExactlyOnceWith({ sort: 'logged_count', q: 'varda', limit: 60 })
    expect(wrapper.get('.creator').attributes('href')).toBe('/creators/c1')
    expect(wrapper.get('.creator').text()).toContain('1 entry · Film and TV, Reading')
  })
})
