import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({ next: vi.fn(), undoMerge: vi.fn() }))

vi.mock('@/api/client', () => ({
  mergeLog: () => ({ next: mocks.next }),
  undoMerge: mocks.undoMerge,
  toProblem: (error: Error) => ({ type: 'about:blank', title: 'Conflict', status: 409, detail: error.message }),
}))

import { readonlyAccess } from '@/api/session'
import type { MergeLogEntry } from '@/api/types'
import MergeHistory from '../MergeHistory.vue'

function entry(id: number, values: Partial<MergeLogEntry> = {}): MergeLogEntry {
  return {
    id,
    subject: 'creator',
    operation: 'merge',
    winner_id: 'a',
    loser_ids: ['b'],
    winner_name: 'Prince',
    other_names: ['The Artist'],
    decision: null,
    performed_at: '2026-01-01T00:00:00Z',
    undone_at: null,
    undo_url: `/api/v1/merge-log/${id}/undo`,
    ...values,
  }
}

async function render(...items: MergeLogEntry[]) {
  mocks.next.mockResolvedValue({ items, done: true })
  const wrapper = mount(MergeHistory)
  await flushPromises()
  return wrapper
}

describe('MergeHistory', () => {
  beforeEach(() => {
    readonlyAccess.value = false
    mocks.undoMerge.mockReset()
    mocks.next.mockClear()
  })

  it('says what each operation did', async () => {
    const wrapper = await render(
      entry(1),
      entry(2, { operation: 'split', winner_name: 'Solo', other_names: ['Band'] }),
      entry(3, { operation: 'split', winner_name: null, other_names: ['Band'] }),
      entry(4, { loser_ids: [], decision: 'ignored' }),
      entry(5, { loser_ids: [], decision: 'linked' }),
      entry(6, { loser_ids: [], undone_at: '2026-01-02T00:00:00Z' }),
    )

    expect(wrapper.findAll('.history__text > span:first-child').map((line) => line.text())).toEqual([
      'Merged “The Artist” into “Prince”',
      'Split “Solo” off “Band”',
      'Split credits off “Band”',
      'Kept “Prince” and “The Artist” apart',
      'Confirmed “Prince” and “The Artist” are the same',
      'Decided about “Prince” and “The Artist”',
    ])
    expect(wrapper.findAll('button')).toHaveLength(5)
  })

  it('undoes an operation in place and tells its parent', async () => {
    mocks.undoMerge.mockResolvedValue({ undone: true })
    const wrapper = await render(entry(1), entry(2))

    await wrapper.get('button[aria-label="Undo: Merged “The Artist” into “Prince”"]').trigger('click')
    await flushPromises()

    expect(mocks.undoMerge).toHaveBeenCalledExactlyOnceWith(1)
    expect(wrapper.emitted('undone')).toHaveLength(1)
    expect(wrapper.findAll('li').map((row) => row.text().includes('undone'))).toEqual([true, false])
    expect(mocks.next).toHaveBeenCalledTimes(1)
  })

  it('shows why an undo was refused next to the operation', async () => {
    mocks.undoMerge.mockRejectedValue(new Error('Undo that merge first.'))
    const wrapper = await render(entry(1), entry(2))

    await wrapper.findAll('button')[1]!.trigger('click')
    await flushPromises()

    expect(wrapper.findAll('li').map((row) => row.text().includes('Undo that merge first.'))).toEqual([false, true])
    expect(wrapper.emitted('undone')).toBeUndefined()
  })
})
