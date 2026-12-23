import { mount } from '@vue/test-utils'
import { nextTick } from 'vue'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => {
  const provider = {
    id: 'fixture',
    name: 'Fixture provider',
    enabled: false,
    status: 'disabled' as const,
    acquisition: 'export' as const,
    reviewed: true,
    capabilities: ['file_import'] as const,
    media_types: ['book'] as const,
    last_success_at: null,
    next_run_at: null,
    consecutive_failures: 0,
    last_error: null,
    file_pinned_settings: [],
    current_settings: {},
    last_check: {
      status: 'failure' as 'pending' | 'failure' | 'success',
      lineage_id: 'check-lineage',
      requested_at: '2026-08-08T10:00:00Z',
      completed_at: '2026-08-08T10:00:01Z',
      detail: 'token rejected',
      error_class: 'auth' as 'auth' | null,
    },
  }
  const secondProvider = { ...provider, id: 'fixture-two', name: 'Second provider', last_check: null }

  return {
    provider,
    secondProvider,
    providers: vi.fn().mockResolvedValue([provider, secondProvider]),
    checkProvider: vi.fn().mockResolvedValue({ lineage_id: 'new-check-lineage' }),
    importProviderFile: vi.fn(),
    latestProviderRun: vi.fn(),
    providerConfigSchema: vi.fn(),
    setProviderEnabled: vi.fn(),
    syncStatus: vi.fn().mockResolvedValue({
      type: 'snapshot',
      generated_at: '2026-08-08T10:00:00Z',
      providers: [],
      runs: [],
    }),
    syncProvider: vi.fn(),
    updateProviderConfig: vi.fn(),
  }
})

vi.mock('@/api/client', () => ({
  checkProvider: mocks.checkProvider,
  importProviderFile: mocks.importProviderFile,
  latestProviderRun: mocks.latestProviderRun,
  providerConfigSchema: mocks.providerConfigSchema,
  providers: mocks.providers,
  setProviderEnabled: mocks.setProviderEnabled,
  syncStatus: mocks.syncStatus,
  syncProvider: mocks.syncProvider,
  toProblem: (error: unknown) => ({
    type: 'about:blank',
    title: 'Something went wrong',
    status: 0,
    detail: error instanceof Error ? error.message : String(error),
  }),
  updateProviderConfig: mocks.updateProviderConfig,
}))

import { readonlyAccess } from '@/api/session'

import Providers from '../Providers.vue'

async function settle(): Promise<void> {
  await Promise.resolve()
  await nextTick()
}

describe('Providers provider checks', () => {
  beforeEach(() => {
    readonlyAccess.value = false
    mocks.secondProvider.last_check = null
    mocks.provider.last_check = {
      status: 'failure',
      lineage_id: 'check-lineage',
      requested_at: '2026-08-08T10:00:00Z',
      completed_at: '2026-08-08T10:00:01Z',
      detail: 'token rejected',
      error_class: 'auth',
    }
    mocks.providers.mockResolvedValue([mocks.provider, mocks.secondProvider])
    mocks.checkProvider.mockImplementation(async () => {
      mocks.provider.last_check = {
        status: 'success',
        lineage_id: 'new-check-lineage',
        requested_at: '2026-08-08T10:01:00Z',
        completed_at: '2026-08-08T10:01:01Z',
        detail: 'credentials accepted',
        error_class: null,
      }
      return { lineage_id: 'new-check-lineage' }
    })
  })

  afterEach(() => {
    readonlyAccess.value = false
    vi.useRealTimers()
    vi.clearAllMocks()
  })

  it('renders a latest diagnostic and allows checking a disabled provider', async () => {
    vi.useFakeTimers()
    const wrapper = mount(Providers)
    await settle()

    expect(wrapper.text()).toContain('Latest provider check')
    expect(wrapper.text()).toContain('failure')
    expect(wrapper.text()).toContain('check-lineage')
    expect(wrapper.text()).toContain('token rejected')
    expect(wrapper.text()).toContain('auth')
    expect(wrapper.findAll('time').map((time) => time.attributes('datetime'))).toEqual([
      '2026-08-08T10:00:00.000Z',
      '2026-08-08T10:00:01.000Z',
    ])

    const button = wrapper.findAll('button').find((candidate) => candidate.text() === 'Check provider')
    expect(button).toBeDefined()
    expect(button?.attributes('disabled')).toBeUndefined()

    const pendingProvider = {
      ...mocks.provider,
      last_check: {
        status: 'pending' as const,
        lineage_id: 'new-check-lineage',
        requested_at: '2026-08-08T10:01:00Z',
        completed_at: null,
        detail: null,
        error_class: null,
      },
    }
    const completedProvider = {
      ...mocks.provider,
      last_check: {
        ...pendingProvider.last_check,
        status: 'success' as const,
        completed_at: '2026-08-08T10:01:01Z',
        detail: 'credentials accepted',
      },
    }
    mocks.providers.mockReset()
    mocks.providers
      .mockResolvedValueOnce([pendingProvider, mocks.secondProvider])
      .mockResolvedValueOnce([completedProvider, mocks.secondProvider])
    mocks.checkProvider.mockResolvedValueOnce({ lineage_id: 'new-check-lineage' })

    await button!.trigger('click')
    await settle()

    expect(mocks.checkProvider).toHaveBeenCalledWith('fixture')
    expect(wrapper.text()).toContain('Provider check queued.')
    await vi.advanceTimersByTimeAsync(5000)
    await settle()

    expect(wrapper.text()).toContain('Provider check success.')
    expect(wrapper.text()).toContain('credentials accepted')
    wrapper.unmount()
  })

  it('does not offer the write action to a read-only credential', async () => {
    readonlyAccess.value = true
    const wrapper = mount(Providers)
    await settle()

    expect(wrapper.findAll('button').map((button) => button.text())).not.toContain('Check provider')
  })

  it('sorts enabled providers first without changing the API result order', async () => {
    const disabled = { ...mocks.provider, enabled: false }
    const enabled = { ...mocks.secondProvider, enabled: true }
    const response = Object.freeze([disabled, enabled])
    mocks.providers.mockResolvedValueOnce(response)
    const wrapper = mount(Providers)
    await settle()

    expect(wrapper.findAll('li.card h2').map((heading) => heading.text())).toEqual([
      enabled.name,
      disabled.name,
    ])
    expect(response.map((provider) => provider.id)).toEqual([disabled.id, enabled.id])
    wrapper.unmount()
  })

  it('stops checking after the provider view unmounts', async () => {
    vi.useFakeTimers()
    const pendingProvider = {
      ...mocks.provider,
      last_check: {
        status: 'pending' as const,
        lineage_id: 'new-check-lineage',
        requested_at: '2026-08-08T10:01:00Z',
        completed_at: null,
        detail: null,
        error_class: null,
      },
    }
    mocks.providers.mockReset()
    mocks.providers
      .mockResolvedValueOnce([mocks.provider, mocks.secondProvider])
      .mockResolvedValueOnce([pendingProvider, mocks.secondProvider])
    mocks.checkProvider.mockResolvedValueOnce({ lineage_id: 'new-check-lineage' })

    const wrapper = mount(Providers)
    await vi.advanceTimersByTimeAsync(0)
    const check = wrapper.findAll('button').find((button) => button.text() === 'Check provider')
    await check!.trigger('click')
    await settle()
    const requests = mocks.providers.mock.calls.length

    wrapper.unmount()
    await vi.advanceTimersByTimeAsync(60_000)

    expect(mocks.providers).toHaveBeenCalledTimes(requests)
  })

  it('disables actions on every card while a provider action is pending', async () => {
    let finish!: () => void
    mocks.setProviderEnabled.mockImplementation(() => new Promise<void>((resolve) => { finish = resolve }))
    const wrapper = mount(Providers)
    await settle()

    const enable = wrapper.findAll('button').filter((button) => button.text() === 'Enable')
    expect(enable).toHaveLength(2)
    await enable[0]!.trigger('click')
    await nextTick()

    expect(wrapper.findAll('button').filter((button) => button.text() === 'Enable')
      .every((button) => button.attributes('disabled') !== undefined)).toBe(true)

    finish()
    await settle()
  })

  it('edits one setting without retyping the rest or losing a saved credential', async () => {
    const configured = {
      ...mocks.provider,
      current_settings: { username: 'dawn', region: 'eu' },
      saved_secret_settings: ['token'],
    }
    mocks.providers.mockResolvedValue([configured, mocks.secondProvider])
    mocks.providerConfigSchema.mockResolvedValue({
      required: ['username', 'token'],
      properties: {
        username: { type: 'string' },
        token: { type: 'string', writeOnly: true },
        region: { type: 'string', default: 'us' },
      },
    })
    const wrapper = mount(Providers)
    await settle()
    await wrapper.findAll('button').find((button) => button.text() === 'Configure provider')!.trigger('click')
    await settle()

    const username = wrapper.get<HTMLInputElement>('#config-fixture-username')
    expect(username.element.value).toBe('dawn')
    await username.setValue('dusk')
    await wrapper.get('#config-fixture-region').setValue('')
    await wrapper.get('form.schema-form').trigger('submit')
    await settle()

    // The token is not mentioned, so the API keeps it; the emptied optional field is reset.
    expect(mocks.updateProviderConfig).toHaveBeenCalledWith('fixture', { username: 'dusk', region: null })
    wrapper.unmount()
  })

  it('never uploads a file chosen for one provider to another', async () => {
    mocks.providers.mockResolvedValue([
      { ...mocks.provider, enabled: true },
      { ...mocks.secondProvider, enabled: true },
    ])
    const wrapper = mount(Providers)
    await settle()
    const file = new File(['a'], 'export.csv')
    const input = wrapper.get('#import-fixture')
    Object.defineProperty(input.element, 'files', { value: [file] })
    await input.trigger('change')

    const upload = wrapper.findAll('button').filter((button) => button.text() === 'Upload and import')
    expect(upload.map((button) => button.attributes('disabled') === undefined)).toEqual([true, false])
    await upload[0]!.trigger('click')
    await settle()

    expect(mocks.importProviderFile).toHaveBeenCalledExactlyOnceWith('fixture', file)
    expect(wrapper.get('#import-fixture').element).not.toBe(input.element)
    wrapper.unmount()
  })
})
