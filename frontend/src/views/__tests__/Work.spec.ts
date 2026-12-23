import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'

const mocks = vi.hoisted(() => ({
  creators: vi.fn(),
  deleteEntry: vi.fn(),
  mergeWork: vi.fn(),
  undoMerge: vi.fn(),
  work: vi.fn(),
  works: vi.fn(),
}))

vi.mock('@/api/client', () => ({
  ...mocks,
  toProblem: (error: Error) => ({ type: 'about:blank', title: 'Conflict', status: 409, detail: error.message }),
}))
vi.mock('@/api/providerNames', () => ({ providerName: (id: string) => id.toUpperCase() }))

import { readonlyAccess } from '@/api/session'
import Work from '../Work.vue'

enableAutoUnmount(afterEach)

const TEN = { scale_id: 'ten', scale_max: 10, normalized: 89 }
const credit = { work_id: 'w1', work_title: 'Solaris', position: 0, link_confidence: 'asserted' }
const solaris = {
  id: 'w1',
  title: 'Solaris',
  media_type: 'film',
  media_family: 'screen',
  release_year: 1972,
  entry_count: 2,
  rating: { raw: 9, ...TEN },
  creators: [{ id: 'c1', name: 'Andrei Tarkovsky' }],
  entries: [
    { id: 5, work_id: 'w1', provider_id: 'letterboxd', kind: 'rewatch', logged_at: '2026-05-02T00:00:00Z', logged_precision: 'day', rating: { raw: 9, ...TEN } },
    { id: 4, work_id: 'w1', provider_id: 'letterboxd', kind: 'watch', logged_at: '2020-05-02T00:00:00Z', logged_precision: 'day' },
  ],
  opinions: [],
  credits: [
    { ...credit, id: 1, creator_id: 'c1', creator_name: 'Andrei Tarkovsky', role: 'director', source: 'letterboxd' },
    { ...credit, id: 2, creator_id: 'c1', creator_name: 'Andrei Tarkovsky', role: 'director', source: 'trakt' },
    { ...credit, id: 3, creator_id: 'c2', creator_name: 'Natalya Bondarchuk', role: 'cast', source: 'trakt', credited_as: 'N. Bondarchuk' },
  ],
}

async function open(found: object = {}) {
  mocks.work.mockResolvedValue({ ...solaris, ...found })
  const blank = { template: '<p />' }
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/works/:id', name: 'work', component: Work },
      { path: '/creators/:id', name: 'creator', component: blank },
    ],
  })
  await router.push('/works/w1')
  const wrapper = mount({ template: '<RouterView />' }, { global: { plugins: [router] } })
  await flushPromises()
  return wrapper
}

function press(wrapper: Awaited<ReturnType<typeof open>>, text: string) {
  return wrapper.findAll('button').find((button) => button.text() === text)!.trigger('click')
}

beforeEach(() => {
  readonlyAccess.value = false
  mocks.works.mockReturnValue({ next: vi.fn().mockResolvedValue({ items: [{ ...solaris, id: 'w2', release_year: null }, solaris], done: true }) })
})

afterEach(() => {
  readonlyAccess.value = undefined
  vi.restoreAllMocks()
  vi.clearAllMocks()
})

describe('work page', () => {
  it('links everyone credited, once for each role', async () => {
    const wrapper = await open()
    const credits = wrapper.get('.credits').findAll('a')
    expect(credits.map((link) => [link.text(), link.attributes('href')])).toEqual([
      ['Andrei Tarkovsky', '/creators/c1'],
      ['Natalya Bondarchuk', '/creators/c2'],
    ])
    expect(wrapper.get('.credits').text()).toContain('as N. Bondarchuk')
    expect(wrapper.get('.hero').text()).toContain('Logged 2 times')
  })

  it('shows what was written, and does not repeat a rating that is beside its entry', async () => {
    const opinion = { work_id: 'w1', provider_id: 'letterboxd', rating: { raw: 9, ...TEN } }
    const wrapper = await open({
      opinions: [
        { ...opinion, id: 1 },
        { ...opinion, id: 2, provider_id: 'trakt' },
        { ...opinion, id: 3, review_text: '<p>Slow <b>and</b> good.</p>', review_format: 'html' },
        { ...opinion, id: 4, review_text: 'He stays.', review_format: 'plain', contains_spoilers: true },
      ],
    })
    const shown = wrapper.findAll('.opinion')
    expect(shown).toHaveLength(3)
    expect(shown[0]!.text()).toContain('TRAKT')
    expect(shown[1]!.get('.opinion__text').text()).toBe('Slow and good.')
    expect(shown[2]!.find('details').exists()).toBe(true)
  })

  it('merges a duplicate found by its title, and undoes it', async () => {
    mocks.mergeWork.mockResolvedValue({ id: 31 })
    const wrapper = await open()
    await press(wrapper, 'Merge a duplicate')
    await flushPromises()

    expect(mocks.works).toHaveBeenCalledWith({ q: 'Solaris', limit: 20 })
    // The work itself is among the results, and cannot be merged into itself.
    const choices = wrapper.findAll('dialog input[type="checkbox"]')
    expect(choices).toHaveLength(1)
    await choices[0]!.setValue(true)
    await wrapper.get('dialog form').trigger('submit')
    await flushPromises()

    expect(mocks.mergeWork).toHaveBeenCalledExactlyOnceWith('w1', ['w2'])
    expect(wrapper.find('dialog').exists()).toBe(false)
    expect(wrapper.text()).toContain('Merged 1 work into this one.')
    expect(mocks.work).toHaveBeenCalledTimes(2)

    await press(wrapper, 'Undo')
    await flushPromises()
    expect(mocks.undoMerge).toHaveBeenCalledExactlyOnceWith(31)
    expect(wrapper.text()).toContain('Undone.')
    expect(wrapper.findAll('button').some((button) => button.text() === 'Undo')).toBe(false)
  })

  it('keeps the dialog and the choice while a merge runs, and when it is refused', async () => {
    let refuse!: (reason: Error) => void
    mocks.mergeWork.mockReturnValue(new Promise((_, reject) => { refuse = reject }))
    const wrapper = await open()
    await press(wrapper, 'Merge a duplicate')
    await flushPromises()
    await wrapper.get('dialog input[type="checkbox"]').setValue(true)
    await wrapper.get('dialog form').trigger('submit')

    expect(wrapper.get('dialog button[type="submit"]').text()).toBe('Merging…')
    expect(wrapper.get('dialog button[type="submit"]').attributes('disabled')).toBeDefined()
    await wrapper.get('dialog').trigger('cancel')
    expect(wrapper.find('dialog').exists()).toBe(true)

    refuse(new Error('a season cannot be merged into its own show'))
    await flushPromises()
    expect(wrapper.get('dialog').text()).toContain('a season cannot be merged into its own show')
    expect(wrapper.get('dialog button[type="submit"]').text()).toBe('Merge 1 work')
  })

  it('deletes an entry only after asking', async () => {
    const ask = vi.spyOn(window, 'confirm').mockReturnValue(false)
    const wrapper = await open()
    await wrapper.get('.entry__delete').trigger('click')
    expect(mocks.deleteEntry).not.toHaveBeenCalled()

    ask.mockReturnValue(true)
    await wrapper.get('.entry__delete').trigger('click')
    await flushPromises()
    expect(mocks.deleteEntry).toHaveBeenCalledExactlyOnceWith(5)
    expect(wrapper.text()).toContain('Entry deleted.')
  })

  it('offers no changes to a reader', async () => {
    readonlyAccess.value = true
    const wrapper = await open()
    expect(wrapper.findAll('button')).toHaveLength(0)
  })
})
