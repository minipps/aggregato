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
})
