import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { shallowRef } from 'vue'
import { createMemoryHistory, createRouter } from 'vue-router'

import type { SyncRun, SyncSnapshot } from '@/api/types'

const mocks = vi.hoisted(() => ({ syncRuns: vi.fn(), syncRunDiagnostics: vi.fn() }))
const snapshot = shallowRef<Partial<SyncSnapshot> | undefined>()

vi.mock('@/api/client', () => ({
  ...mocks,
  providers: vi.fn().mockResolvedValue([
    { id: 'spotify', name: 'Spotify', enabled: true },
    { id: 'letterboxd', name: 'Letterboxd', enabled: true },
    { id: 'koito', name: 'Koito', enabled: false },
  ]),
  toProblem: (error: Error) => ({ type: 'about:blank', title: error.message, status: 404 }),
}))
vi.mock('@/api/syncStream', () => ({ useSyncStream: () => ({ snapshot }) }))

import { loadProviderNames } from '@/api/providerNames'
import { readonlyAccess } from '@/api/session'
import SyncHistory from '../SyncHistory.vue'

enableAutoUnmount(afterEach)

const run: SyncRun = {
  id: 1,
  provider_id: 'spotify',
  lineage_id: 'a',
  attempt: 1,
  mode: 'incremental',
  status: 'success',
  phase: 'finished',
  started_at: '2026-05-10T10:00:00Z',
  finished_at: '2026-05-10T10:00:40Z',
  updated_at: '2026-05-10T10:00:40Z',
  items_seen: 50,
  items_written: 3,
  items_failed: 1,
  checkpoint_count: 2,
}

function answer(...items: SyncRun[]): void {
  mocks.syncRuns.mockImplementation(() => ({ next: vi.fn().mockResolvedValue({ items, done: true }) }))
}

async function open(path = '/sync-history') {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [{ path: '/sync-history', name: 'sync-history', component: SyncHistory }],
  })
  await router.push(path)
  const wrapper = mount(SyncHistory, { attachTo: document.body, global: { plugins: [router] } })
  await flushPromises()
  return { wrapper, router }
}

/** Open or close a log. The event for it arrives a moment later, as in a browser. */
async function show(details: HTMLDetailsElement, open: boolean): Promise<void> {
  details.open = open
  await vi.waitFor(() => new Promise((resolve) => { details.addEventListener('toggle', resolve, { once: true }) }))
  await flushPromises()
}

beforeEach(async () => {
  await loadProviderNames()
  readonlyAccess.value = false
  answer(run)
})

afterEach(() => {
  snapshot.value = undefined
  readonlyAccess.value = undefined
  vi.clearAllMocks()
})

describe('sync history', () => {
  it('lists the runs of all providers at once and says what came of them', async () => {
    answer(
      run,
      { ...run, id: 2, provider_id: 'letterboxd', status: 'partial', attempt: 2, error_message: 'The feed ended early.' },
      { ...run, id: 3, items_seen: 0, items_written: 0, items_failed: 0 },
      { ...run, id: 4, items_seen: 5000, items_written: 1900, items_failed: 0 },
    )
    const { wrapper } = await open()

    expect(mocks.syncRuns).toHaveBeenCalledExactlyOnceWith({})
    const [first, second, third, fourth] = wrapper.findAll('ol > li').map((row) => row.text())
    expect(first).toContain('Spotify')
    expect(first).toContain('took 40 sec · 50 records, 3 written, 46 unchanged, 1 could not be stored')
    expect(second).toContain('attempt 2')
    // It stopped early, so nothing is known about the rest.
    expect(second).toContain('50 records, 3 written, 1 could not be stored')
    expect(second).toContain('The feed ended early.')
    expect(third).toContain('Nothing new')
    expect(fourth).toContain('5,000 records, 1,900 written, 3,100 unchanged')
  })

  it('keeps its filters in the address', async () => {
    const { wrapper, router } = await open('/sync-history?provider=spotify')
    expect(mocks.syncRuns).toHaveBeenLastCalledWith({ provider: 'spotify' })
    const [provider, result] = wrapper.findAll('select')
    expect(provider!.findAll('option').map((option) => option.text())).toEqual(['All providers', 'Spotify', 'Letterboxd'])

    await result!.setValue('problems')
    await flushPromises()
    expect(mocks.syncRuns).toHaveBeenLastCalledWith({ provider: 'spotify', status: ['failed', 'partial'] })
    expect(router.currentRoute.value.query).toEqual({ provider: 'spotify', result: 'problems' })
  })

  it('shows what runs and waits now, and reads the list again when it ends', async () => {
    const live = { ...run, id: 9, provider_id: 'letterboxd', status: 'running', phase: 'fetching', progress_percent: 45 } as SyncRun
    snapshot.value = {
      runs: [live],
      providers: [{ id: 'spotify', enabled: true, status: 'idle', requested_mode: 'full' }],
    }
    answer(live, run)
    const { wrapper } = await open()

    const top = wrapper.get('[aria-label="Running now"]')
    expect(top.text()).toContain('Fetching records · 45%')
    expect(top.text()).toContain('Waiting to start')
    // The run is in the list as well, but it is one run.
    expect(wrapper.findAll('ol > li')).toHaveLength(1)

    answer({ ...live, status: 'success' }, run)
    snapshot.value = { runs: [], providers: [] }
    await flushPromises()
    expect(wrapper.find('[aria-label="Running now"]').exists()).toBe(false)
    expect(wrapper.findAll('ol > li')).toHaveLength(2)
  })

  it('reads the log of a run once it is opened, and again only after an error', async () => {
    mocks.syncRunDiagnostics.mockRejectedValueOnce(new Error('Sync run not found'))
    const { wrapper } = await open()
    expect(mocks.syncRunDiagnostics).not.toHaveBeenCalled()
    const { element } = wrapper.get<HTMLDetailsElement>('details')
    await show(element, true)
    expect(wrapper.text()).toContain('Sync run not found')

    mocks.syncRunDiagnostics.mockResolvedValue({
      run_id: 1,
      log: 'fetched page 1',
      raw_responses: [{ status: 200, method: 'GET', url: 'https://api.example/recent' }],
    })
    for (const open of [false, true, false, true]) await show(element, open)
    expect(mocks.syncRunDiagnostics).toHaveBeenCalledTimes(2)
    expect(mocks.syncRunDiagnostics).toHaveBeenLastCalledWith('spotify', 1)
    expect(wrapper.text()).toContain('fetched page 1')
    expect(wrapper.text()).toContain('200 GET https://api.example/recent')
  })

  it('offers no logs to a read-only credential', async () => {
    readonlyAccess.value = true
    const { wrapper } = await open()
    expect(wrapper.findAll('ol > li')).toHaveLength(1)
    expect(wrapper.find('details').exists()).toBe(false)
  })
})
