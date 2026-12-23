import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'

const mocks = vi.hoisted(() => ({
  creator: vi.fn(),
  creators: vi.fn(),
  mergeCreator: vi.fn(),
  splitCreator: vi.fn(),
  undoMerge: vi.fn(),
  works: vi.fn(),
}))

vi.mock('@/api/client', () => ({
  ...mocks,
  toProblem: (error: Error) => ({ type: 'about:blank', title: 'Conflict', status: 409, detail: error.message }),
}))
vi.mock('@/api/providerNames', () => ({ providerName: (id: string) => id.toUpperCase() }))

import { readonlyAccess } from '@/api/session'
import Creator from '../Creator.vue'

enableAutoUnmount(afterEach)

const credit = { creator_id: 'c1', position: 0, link_confidence: 'matched', source: 'spotify' }

function answer(...items: unknown[]) {
  return () => ({ next: vi.fn().mockResolvedValue({ items, done: true }) })
}

async function open(path = '/creators/c1') {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/works/:id', name: 'work', component: { template: '<p />' } },
      { path: '/creators/:id', name: 'creator', component: Creator },
    ],
  })
  await router.push(path)
  const wrapper = mount({ template: '<RouterView />' }, { global: { plugins: [router] } })
  await flushPromises()
  return wrapper
}

function press(wrapper: Awaited<ReturnType<typeof open>>, text: string) {
  return wrapper.findAll('button').find((button) => button.text() === text)!.trigger('click')
}

beforeEach(() => {
  readonlyAccess.value = false
  mocks.creator.mockResolvedValue({
    id: 'c1',
    name: 'Björk',
    kind: 'person',
    logged_count: 40,
    aliases: [{ name: 'Björk', media_family: 'audio' }, { name: 'Björk Guðmundsdóttir', media_family: 'screen' }],
    credits_by_role: {
      performer: [{ ...credit, id: 7, role: 'performer', work_id: 'w1', work_title: 'Jóga' }],
      cast: [{ ...credit, id: 9, role: 'cast', work_id: 'w2', work_title: 'Dancer in the Dark' }],
    },
  })
  mocks.works.mockImplementation(answer({
    id: 'w1',
    title: 'Jóga',
    media_type: 'track',
    media_family: 'audio',
    creators: [{ id: 'c1', name: 'Björk' }, { id: 'c3', name: 'Howie B' }],
  }))
})

afterEach(() => {
  readonlyAccess.value = undefined
  vi.useRealTimers()
  vi.clearAllMocks()
})

describe('creator page', () => {
  it('lists their works, last logged first', async () => {
    const wrapper = await open()
    expect(mocks.works).toHaveBeenCalledExactlyOnceWith({ creator: 'c1', sort: 'last_logged_at', limit: 60 })
    expect(wrapper.get('.work a').attributes('href')).toBe('/works/w1')
    // Only who else made it: the page is about the other one.
    expect(wrapper.get('.work__by').text()).toBe('Howie B')
    expect(wrapper.get('.page-head').text()).toContain('Person · 40 entries logged')
    expect(wrapper.get('.page-head').text()).toContain('Also known as Björk Guðmundsdóttir')
  })

  it('narrows them to one role, in another order', async () => {
    const wrapper = await open('/creators/c1?role=cast')
    expect(mocks.works).toHaveBeenLastCalledWith({ creator: 'c1', role: 'cast', sort: 'last_logged_at', limit: 60 })
    await wrapper.get('#creator-sort').setValue('newest')
    await flushPromises()
    expect(mocks.works).toHaveBeenLastCalledWith({ creator: 'c1', role: 'cast', sort: 'release_year', limit: 60 })
  })

  it('merges a duplicate found under another name', async () => {
    vi.useFakeTimers()
    mocks.creators.mockImplementation(({ q }: { q: string }) =>
      answer(...(q === 'Bjork' ? [{ id: 'c2', name: 'Bjork', logged_count: 3, families: ['audio'] }] : []))())
    mocks.mergeCreator.mockResolvedValue({ id: 8 })
    const wrapper = await open()
    await press(wrapper, 'Merge a duplicate')
    await flushPromises()
    expect(wrapper.get('dialog').text()).toContain('No other creator matches')

    await wrapper.get('dialog input[type="search"]').setValue('Bjork')
    await vi.advanceTimersByTimeAsync(300)
    expect(wrapper.get('dialog').text()).toContain('Music · 3 entries')
    await wrapper.get('dialog input[type="checkbox"]').setValue(true)
    await wrapper.get('dialog form').trigger('submit')
    await flushPromises()

    expect(mocks.mergeCreator).toHaveBeenCalledExactlyOnceWith('c1', ['c2'])
    expect(wrapper.find('dialog').exists()).toBe(false)
    expect(mocks.works).toHaveBeenCalledTimes(2)
  })

  it('splits off credits chosen by the title of their work', async () => {
    mocks.splitCreator.mockRejectedValueOnce(new Error('every credit was chosen')).mockResolvedValue({ id: 9 })
    const wrapper = await open()
    await press(wrapper, 'Split')

    const credits = wrapper.findAll('.split__credit')
    expect(credits.map((row) => row.get('strong').text())).toEqual(['Dancer in the Dark', 'Jóga'])
    await credits[0]!.get('input').setValue(true)
    await wrapper.get('dialog form').trigger('submit')
    await flushPromises()
    expect(wrapper.get('dialog').text()).toContain('every credit was chosen')

    await wrapper.get('#split-name').setValue(' Somebody else ')
    await wrapper.get('dialog form').trigger('submit')
    await flushPromises()
    expect(mocks.splitCreator).toHaveBeenLastCalledWith('c1', [9], 'Somebody else')
    expect(wrapper.find('dialog').exists()).toBe(false)
    expect(wrapper.text()).toContain('Split off 1 credit.')
  })
})
