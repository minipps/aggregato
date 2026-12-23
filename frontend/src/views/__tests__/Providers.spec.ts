import { enableAutoUnmount, flushPromises, mount, type DOMWrapper } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { shallowRef } from 'vue'
import { createMemoryHistory, createRouter } from 'vue-router'

import type { LastCheck, Provider, SyncSnapshot } from '@/api/types'

const mocks = vi.hoisted(() => ({
  checkProvider: vi.fn(),
  importProviderFile: vi.fn(),
  providerConfigSchema: vi.fn(),
  providers: vi.fn(),
  refreshAttention: vi.fn(),
  setProviderEnabled: vi.fn(),
  syncProvider: vi.fn(),
  updateProviderConfig: vi.fn(),
}))
const snapshot = shallowRef<Partial<SyncSnapshot> | undefined>()

vi.mock('@/api/client', () => ({
  ...mocks,
  toProblem: (error: Error) => ({ type: 'about:blank', title: 'Conflict', status: 409, detail: error.message }),
}))
vi.mock('@/api/attention', () => ({ refreshAttention: mocks.refreshAttention }))
vi.mock('@/api/syncStream', () => ({ useSyncStream: () => ({ snapshot }) }))

import { readonlyAccess } from '@/api/session'
import Providers from '../Providers.vue'

enableAutoUnmount(afterEach)

const spotify: Provider = {
  id: 'spotify',
  name: 'Spotify',
  enabled: true,
  status: 'idle',
  acquisition: 'api',
  reviewed: true,
  capabilities: ['poll', 'backfill'],
  media_types: ['track'],
  last_success_at: '2026-05-10T10:00:00Z',
  next_run_at: '2026-05-10T13:00:00Z',
  last_check: null,
}
const letterboxd: Provider = {
  ...spotify,
  id: 'letterboxd',
  name: 'Letterboxd',
  enabled: false,
  status: 'disabled',
  media_types: ['film', 'tv'],
  last_success_at: null,
  next_run_at: null,
}
const checked = (status: LastCheck['status'], detail: string | null = null): LastCheck =>
  ({ status, detail, lineage_id: 'check-1' })

/** What the API says from now on. */
function answer(...list: Provider[]): void {
  mocks.providers.mockResolvedValue(list)
}

async function open() {
  const blank = { template: '<p />' }
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/', component: blank },
      { path: '/sync-history', name: 'sync-history', component: blank },
    ],
  })
  const wrapper = mount(Providers, { attachTo: document.body, global: { plugins: [router] } })
  await flushPromises()
  return wrapper
}

function press(within: Pick<DOMWrapper<Element>, 'findAll'>, text: string) {
  return within.findAll('button').find((button) => button.text().startsWith(text))!.trigger('click')
}

beforeEach(() => {
  vi.useFakeTimers({ now: new Date('2026-05-10T12:00:00Z') })
  readonlyAccess.value = false
  answer(spotify, letterboxd)
  mocks.checkProvider.mockResolvedValue({ lineage_id: 'check-1' })
  mocks.providerConfigSchema.mockResolvedValue({
    required: ['username'],
    properties: { username: { type: 'string' }, region: { type: 'string', default: 'us' }, token: { type: 'string', writeOnly: true } },
  })
  mocks.setProviderEnabled.mockImplementation((id: string, enabled: boolean) => Promise.resolve({ id, enabled }))
})

afterEach(() => {
  snapshot.value = undefined
  readonlyAccess.value = undefined
  vi.useRealTimers()
  vi.clearAllMocks()
})

describe('connected providers', () => {
  it('are listed apart from the available ones, with when they last synced', async () => {
    const wrapper = await open()
    expect(wrapper.findAll('.card.rows h3').map((name) => name.text())).toEqual(['Spotify Ready'])
    expect(wrapper.get('.card.rows').text()).toContain('Last synced 2 hours ago · next in 1 hour')
    expect(wrapper.findAll('.available h3').map((name) => name.text())).toEqual(['Letterboxd'])
  })

  it('show a running sync, and are read again when it ends', async () => {
    const run = { id: 3, provider_id: 'spotify', status: 'running', phase: 'fetching', progress_percent: 45 } as SyncSnapshot['runs'][number]
    snapshot.value = { providers: [], runs: [run] }
    const wrapper = await open()
    expect(wrapper.get('.card.rows').text()).toContain('Fetching records · 45%')
    expect(wrapper.get('progress').attributes('value')).toBe('45')

    mocks.providers.mockClear()
    snapshot.value = { providers: [], runs: [] }
    await flushPromises()
    expect(mocks.providers).toHaveBeenCalledOnce()
    expect(wrapper.find('progress').exists()).toBe(false)
  })

  it('say what is wrong, and lead to the settings when those are the reason', async () => {
    answer(
      { ...spotify, status: 'degraded', last_error: { error_class: 'auth', message: '401 from the API', action_required: 'Renew the token.' } },
      { ...letterboxd, status: 'misconfigured', last_error: { error_class: 'internal', message: 'username is missing' } },
    )
    const wrapper = await open()
    const [first, second] = wrapper.findAll('.card.rows > li')
    expect(first!.text()).toContain('username is missing')
    expect(second!.text()).toContain('Renew the token.')
    expect(wrapper.findAll('.card.rows button.primary').map((button) => button.text())).toEqual(['Fix settings', 'Fix settings'])

    await second!.get('button.primary').trigger('click')
    expect(wrapper.get('dialog h2').text()).toBe('Spotify settings')
  })

  it('sync on request, once', async () => {
    const wrapper = await open()
    await press(wrapper.get('.card.rows'), 'Sync now')
    await flushPromises()
    expect(mocks.syncProvider).toHaveBeenCalledExactlyOnceWith('spotify', 'incremental')
    expect(wrapper.get('.card.rows [role="status"]').text()).toBe('The sync starts in a moment.')

    snapshot.value = { providers: [{ id: 'spotify', enabled: true, status: 'idle', requested_mode: 'incremental' }], runs: [] }
    await flushPromises()
    expect(wrapper.get('.card.rows').text()).toContain('waiting to start')
    expect(wrapper.get('.provider__actions > button').attributes('disabled')).toBeDefined()
  })

  it('keep the rest in a menu that closes after a choice, on Escape, and from outside', async () => {
    const wrapper = await open()
    const menu = wrapper.get('.more')
    const opener = menu.get('.more__button')
    const isOpen = () => opener.attributes('aria-expanded') === 'true'

    await opener.trigger('click')
    expect(isOpen()).toBe(true)
    await menu.trigger('keydown', { key: 'Escape' })
    expect(isOpen()).toBe(false)
    expect(document.activeElement).toBe(opener.element)

    await opener.trigger('click')
    document.body.dispatchEvent(new Event('pointerdown', { bubbles: true }))
    await flushPromises()
    expect(isOpen()).toBe(false)

    await opener.trigger('click')
    await press(menu, 'Sync everything again')
    await flushPromises()
    expect(isOpen()).toBe(false)
    expect(mocks.syncProvider).toHaveBeenCalledExactlyOnceWith('spotify', 'full')
  })

  it('report how a connection check went', async () => {
    const wrapper = await open()
    await press(wrapper.get('.more'), 'Check the connection')
    await flushPromises()
    expect(wrapper.get('.card.rows').text()).toContain('Trying the connection…')

    answer({ ...spotify, last_check: checked('pending') }, letterboxd)
    await vi.advanceTimersByTimeAsync(2000)
    expect(wrapper.get('.card.rows').text()).toContain('Trying the connection…')
    answer({ ...spotify, last_check: checked('failure', 'token rejected') }, letterboxd)
    await vi.advanceTimersByTimeAsync(2000)
    expect(wrapper.get('.card.rows').text()).toContain('The connection failed: token rejected')
  })

  it('stop asking about a check once the page is left', async () => {
    const wrapper = await open()
    await press(wrapper.get('.more'), 'Check the connection')
    await flushPromises()
    wrapper.unmount()
    mocks.providers.mockClear()
    await vi.advanceTimersByTimeAsync(60_000)
    // One last look at the list is the page's own refresh after the action.
    expect(mocks.providers.mock.calls.length).toBeLessThanOrEqual(1)
  })

  it('take a file only through their own dialog', async () => {
    answer({ ...spotify, capabilities: ['file_import'] }, { ...letterboxd, enabled: true, status: 'idle' })
    const wrapper = await open()
    const imports = wrapper.findAll('.card.rows button').filter((button) => button.text() === 'Import a file')
    expect(imports).toHaveLength(1)
    await imports[0]!.trigger('click')

    const file = new File(['a'], 'export.csv')
    const input = wrapper.get('#import-file')
    expect(wrapper.get('dialog button[type="submit"]').attributes('disabled')).toBeDefined()
    Object.defineProperty(input.element, 'files', { value: [file] })
    await input.trigger('change')
    await wrapper.get('dialog form').trigger('submit')
    await flushPromises()

    expect(mocks.importProviderFile).toHaveBeenCalledExactlyOnceWith('spotify', file)
    expect(wrapper.find('dialog').exists()).toBe(false)
    expect(wrapper.get('.card.rows').text()).toContain('The import starts in a moment.')
  })

  it('can only be looked at with a read-only credential', async () => {
    readonlyAccess.value = true
    const wrapper = await open()
    expect(wrapper.findAll('button')).toHaveLength(0)
    expect(wrapper.find('.available').exists()).toBe(false)
  })
})

describe('setting up a provider', () => {
  async function begin() {
    const wrapper = await open()
    await wrapper.get('[aria-label="Connect Letterboxd"]').trigger('click')
    await flushPromises()
    return wrapper
  }

  it('tries the settings before turning it on', async () => {
    const wrapper = await begin()
    await wrapper.get('#config-username').setValue('dawn')
    await wrapper.get('dialog form').trigger('submit')
    await flushPromises()

    expect(mocks.updateProviderConfig).toHaveBeenCalledExactlyOnceWith('letterboxd', { username: 'dawn', region: 'us', token: null })
    expect(wrapper.get('dialog').text()).toContain('Trying the connection')
    expect(mocks.setProviderEnabled).not.toHaveBeenCalled()

    answer(spotify, { ...letterboxd, last_check: checked('success') })
    await vi.advanceTimersByTimeAsync(2000)
    expect(mocks.setProviderEnabled).toHaveBeenCalledExactlyOnceWith('letterboxd', true)
    expect(wrapper.get('dialog').text()).toContain('Letterboxd is connected')

    await press(wrapper.get('dialog'), 'Done')
    expect(wrapper.find('dialog').exists()).toBe(false)
  })

  it('leaves it off when the check fails, unless told otherwise', async () => {
    const wrapper = await begin()
    await wrapper.get('#config-username').setValue('nobody')
    await wrapper.get('dialog form').trigger('submit')
    await flushPromises()
    answer(spotify, { ...letterboxd, last_check: checked('failure', 'no such profile') })
    await vi.advanceTimersByTimeAsync(2000)

    expect(wrapper.get('dialog').text()).toContain('no such profile')
    expect(wrapper.get<HTMLInputElement>('#config-username').element.value).toBe('nobody')
    expect(mocks.setProviderEnabled).not.toHaveBeenCalled()

    await press(wrapper.get('dialog'), 'Connect anyway')
    await flushPromises()
    expect(mocks.setProviderEnabled).toHaveBeenCalledExactlyOnceWith('letterboxd', true)
  })

  it('says so when no worker answers', async () => {
    const wrapper = await begin()
    await wrapper.get('dialog form').trigger('submit')
    await vi.advanceTimersByTimeAsync(5 * 60 * 1000)
    expect(wrapper.get('dialog').text()).toContain('Is it running?')
  })

  it('shows why settings were refused, and keeps them', async () => {
    mocks.updateProviderConfig.mockRejectedValueOnce(new Error('username is required'))
    const wrapper = await begin()
    await wrapper.get('dialog form').trigger('submit')
    await flushPromises()
    expect(wrapper.get('dialog').text()).toContain('username is required')
    expect(mocks.checkProvider).not.toHaveBeenCalled()
  })

  it('changes one setting without retyping the rest or losing a saved credential', async () => {
    answer({ ...spotify, current_settings: { username: 'dawn', region: 'eu' }, saved_secret_settings: ['token'] })
    const wrapper = await open()
    await press(wrapper.get('.more'), 'Settings')
    await flushPromises()
    expect(wrapper.get<HTMLInputElement>('#config-username').element.value).toBe('dawn')
    await wrapper.get('#config-username').setValue('dusk')
    await wrapper.get('#config-region').setValue('')
    await wrapper.get('dialog form').trigger('submit')
    await flushPromises()

    // The token is not mentioned, so the API keeps it; the emptied optional field is reset.
    expect(mocks.updateProviderConfig).toHaveBeenCalledExactlyOnceWith('spotify', { username: 'dusk', region: null })
    answer({ ...spotify, last_check: checked('success') })
    await vi.advanceTimersByTimeAsync(2000)
    expect(wrapper.get('dialog').text()).toContain('Saved. The connection works.')
    expect(mocks.setProviderEnabled).not.toHaveBeenCalled()
  })

  it('only checks what the configuration file has fixed', async () => {
    answer({ ...spotify, current_settings: { username: 'dawn' }, file_pinned_settings: ['username'] })
    const wrapper = await open()
    await press(wrapper.get('.more'), 'Settings')
    await flushPromises()
    expect(wrapper.get('dialog').text()).toContain('The configuration file sets username.')
    expect(wrapper.get('#config-username').attributes('disabled')).toBeDefined()
    await wrapper.get('dialog form').trigger('submit')
    await flushPromises()
    expect(mocks.updateProviderConfig).not.toHaveBeenCalled()
    expect(mocks.checkProvider).toHaveBeenCalledExactlyOnceWith('spotify')
  })
})
