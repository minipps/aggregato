import { flushPromises, mount } from '@vue/test-utils'
import { describe, expect, it, vi } from 'vitest'

const providerRuns = vi.fn((_id: string) => ({ next: vi.fn().mockResolvedValue({ items: [], done: true }) }))

vi.mock('@/api/client', () => ({
  providers: vi.fn().mockResolvedValue([{ id: 'fixture', name: 'Fixture provider' }]),
  providerRuns: (id: string) => providerRuns(id),
  syncRunDiagnostics: vi.fn(),
}))
vi.mock('@/api/syncStream', () => ({ useSyncStream: () => ({ snapshot: { value: undefined } }) }))

import SyncHistory from '../SyncHistory.vue'

describe('sync history', () => {
  it('requests runs only once a provider is chosen', async () => {
    const wrapper = mount(SyncHistory)
    await flushPromises()
    expect(providerRuns).not.toHaveBeenCalled()

    await wrapper.find('select').setValue('fixture')
    await flushPromises()
    expect(providerRuns).toHaveBeenCalledWith('fixture')
  })

  it('says how many records had not changed, once a run has dealt with all of them', async () => {
    const run = { provider_id: 'fixture', items_seen: 50, items_written: 3, items_failed: 1, mode: 'full', phase: 'finished', checkpoint_count: 2, attempt: 1, started_at: '2026-09-01T12:00:00Z' }
    providerRuns.mockReturnValue({
      next: vi.fn().mockResolvedValue({
        items: [
          { ...run, id: 2, lineage_id: 'b', status: 'success' },
          { ...run, id: 1, lineage_id: 'a', status: 'partial' },
        ],
        done: true,
      }),
    })
    const wrapper = mount(SyncHistory)
    await flushPromises()
    await wrapper.find('select').setValue('fixture')
    await flushPromises()

    expect(wrapper.text()).toContain('50 seen, 3 written, 46 unchanged, 1 failed')
    expect(wrapper.text()).toContain('50 seen, 3 written, 1 failed')
  })
})
