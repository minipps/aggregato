import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import type { ResolutionItem } from '@/api/types'

const next = vi.fn()
const decide = vi.fn()
const undo = vi.fn()
const history = vi.fn()

vi.mock('@/api/client', () => ({
  resolutionQueue: () => ({ next }),
  decideResolution: (...args: unknown[]) => decide(...args),
  undoMerge: (...args: unknown[]) => undo(...args),
  mergeLog: () => ({ next: history }),
  providers: vi.fn().mockResolvedValue([{ id: 'goodreads', name: 'Goodreads' }]),
  attention: vi.fn().mockResolvedValue({ providers: 0, ingest_failures: 0, resolutions: 0 }),
  toProblem: (error: Error) => ({ type: 'about:blank', title: 'Conflict', status: 409, detail: error.message }),
}))

import Resolution from '../Resolution.vue'
import { loadProviderNames } from '@/api/providerNames'
import { readonlyAccess } from '@/api/session'

enableAutoUnmount(afterEach)

const film: ResolutionItem = {
  id: 7,
  subject: 'work',
  provider_id: 'goodreads',
  proposed: { id: 'new', label: 'Crash', title: 'Crash', media_type: 'film', release_year: 1996, creators: [{ id: 'x', name: 'D. Cronenberg' }] },
  candidates: [
    { id: 'first', label: 'Crash', reason: 'same title', media_type: 'film', release_year: 1996, creators: [{ id: 'y', name: 'David Cronenberg' }] },
    { id: 'second', label: 'Crash', reason: 'same title', media_type: 'film', release_year: 1996, creators: [] },
  ],
  created_at: '2026-01-01T00:00:00Z',
}
const person: ResolutionItem = {
  id: 8,
  subject: 'creator',
  provider_id: 'goodreads',
  proposed: { id: 'c1', label: 'Cliff Martinez', families: ['audio'], works: ['Rubber Head', 'I Drive'] },
  candidates: [{ id: 'c2', label: 'Cliff Martinez', reason: 'same name', families: ['screen'], works: ['Drive'] }],
  created_at: '2026-01-01T00:00:00Z',
}

async function open() {
  const wrapper = mount(Resolution, { attachTo: document.body })
  await flushPromises()
  return wrapper
}

async function type(key: string, held: KeyboardEventInit = {}): Promise<void> {
  window.dispatchEvent(new KeyboardEvent('keydown', { key, ...held }))
  await flushPromises()
}

beforeEach(async () => {
  await loadProviderNames()
  readonlyAccess.value = false
  next.mockResolvedValue({ items: [film, person], done: true })
  decide.mockResolvedValue({ id: 12 })
  history.mockResolvedValue({ items: [], done: true })
})

afterEach(() => {
  readonlyAccess.value = undefined
  vi.clearAllMocks()
})

describe('matches to review', () => {
  it('asks in words and shows what tells the two apart', async () => {
    const wrapper = await open()
    const [first, second] = wrapper.findAll('.queue > li')
    expect(first!.get('h2').text()).toBe('Is this the same film?')
    expect(first!.text()).toContain('New from Goodreads')
    expect(first!.text()).toContain('Film · 1996 · D. Cronenberg')
    expect(first!.text()).toContain('Film · 1996 · David Cronenberg')
    expect(second!.get('h2').text()).toBe('Is this the same creator?')
    expect(second!.text()).toContain('Known from Rubber Head and I Drive')
    expect(second!.text()).toContain('Film and TV')
  })

  it('is answered with the buttons', async () => {
    const wrapper = await open()
    await wrapper.get('[aria-label="Same as Crash, 2"]').trigger('click')
    await flushPromises()
    expect(decide).toHaveBeenLastCalledWith(7, 'linked', 'second')
    expect(wrapper.findAll('.queue > li')).toHaveLength(1)

    await wrapper.findAll('button').find((button) => button.text() === 'Not the same')!.trigger('click')
    await flushPromises()
    expect(decide).toHaveBeenLastCalledWith(8, 'created', undefined)
    expect(wrapper.text()).toContain('Nothing to review')
  })

  it('is answered with the keyboard, which goes on to the next question', async () => {
    const wrapper = await open()
    await type('j')
    expect(document.activeElement).toBe(wrapper.findAll('.queue > li')[1]!.element)
    await type('k')
    await type('1')
    expect(decide).toHaveBeenLastCalledWith(7, 'linked', 'first')
    expect(document.activeElement).toBe(wrapper.get('.queue > li').element)
    await type('c')
    expect(decide).toHaveBeenLastCalledWith(8, 'created', undefined)
  })

  it('does not take the browser shortcuts for answers', async () => {
    await open()
    await type('c', { ctrlKey: true })
    await type('c', { metaKey: true })
    await type('1', { altKey: true })
    expect(decide).not.toHaveBeenCalled()
  })

  it('can take back the last answer', async () => {
    const wrapper = await open()
    await type('1')
    expect(wrapper.get('[role="status"]').text()).toContain('Merged into one.')
    await wrapper.findAll('button').find((button) => button.text() === 'Undo')!.trigger('click')
    await flushPromises()

    expect(undo).toHaveBeenCalledWith(12)
    expect(wrapper.get('[role="status"]').text()).toBe('Undone.')
    // The question is back without a page reload, and the history shows both steps.
    expect(next).toHaveBeenCalledTimes(2)
    expect(history).toHaveBeenCalledTimes(3)
    expect(wrapper.findAll('.queue > li')).toHaveLength(2)
  })

  it('answers one question at a time and explains a refused answer', async () => {
    let refuse!: (reason: Error) => void
    decide.mockReturnValueOnce(new Promise((_resolve, reject) => { refuse = reject }))
    const wrapper = await open()
    await type('c')
    await type('c')
    expect(decide).toHaveBeenCalledTimes(1)
    refuse(new Error('This resolution item was already decided.'))
    await flushPromises()
    expect(wrapper.text()).toContain('already decided')
    expect(wrapper.findAll('.queue > li')).toHaveLength(2)
  })

  it('still asks when the record itself or what it was compared with is gone', async () => {
    next.mockResolvedValue({ items: [{ ...film, proposed: { title: 'Crash', media_type: 'film' }, candidates: [] }], done: true })
    const wrapper = await open()
    expect(wrapper.get('.queue > li').text()).toContain('Crash')
    expect(wrapper.text()).toContain('What it was compared with is gone.')
  })
})
