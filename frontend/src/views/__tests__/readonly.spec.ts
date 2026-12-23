/**
 * A read-only credential is offered no write control — not a disabled one it can click, and not a
 * keyboard shortcut that fires a request the server will refuse.
 */

import { mount } from '@vue/test-utils'
import { nextTick } from 'vue'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const decide = vi.fn()
const replay = vi.fn()
const mocks = vi.hoisted(() => ({
  archiveSettings: vi.fn(),
  ingestFailures: vi.fn(),
  updateArchiveSettings: vi.fn(),
  downloadArchive: vi.fn(),
}))

vi.mock('@/api/client', () => ({
  resolutionQueue: () => ({ next: vi.fn().mockResolvedValue({ items: [item], done: true }) }),
  decideResolution: (...args: unknown[]) => decide(...args),
  mergeLog: () => ({ next: vi.fn().mockResolvedValue({ items: [operation], done: true }) }),
  undoMerge: vi.fn(),
  archiveSettings: mocks.archiveSettings,
  updateArchiveSettings: (...args: unknown[]) => mocks.updateArchiveSettings(...args),
  downloadArchive: mocks.downloadArchive,
  ingestFailures: mocks.ingestFailures,
  attention: vi.fn().mockResolvedValue({ providers: 0, ingest_failures: 0, resolutions: 0 }),
  toProblem: (error: Error) => ({ type: 'about:blank', title: error.message, status: 409 }),
  replayFailure: (...args: unknown[]) => replay(...args),
  providers: vi.fn().mockResolvedValue([{ id: 'fixture', name: 'Fixture provider' }]),
  session: vi.fn(),
}))

import { readonlyAccess } from '@/api/session'
import type { ArchiveSettings, IngestFailure } from '@/api/types'
import { theme } from '@/theme'

import IngestFailures from '../IngestFailures.vue'
import Resolution from '../Resolution.vue'
import Settings from '../Settings.vue'

const operation = {
  id: 3,
  subject: 'work',
  operation: 'merge',
  winner_id: 'a',
  loser_ids: ['b'],
  winner_name: 'Kept',
  other_names: ['Copy'],
  decision: null,
  performed_at: '2026-01-01T00:00:00Z',
  undone_at: null,
  undo_url: '/api/v1/merge-log/3/undo',
}

const item = {
  id: 7,
  subject: 'work' as const,
  provider_id: 'fixture',
  candidates: [{ id: 'candidate-id', label: 'Candidate', reason: 'same title and year' }],
  proposed: { id: 'proposed-id', label: 'Proposed' },
  created_at: '2026-01-01T00:00:00Z',
}

const failure: IngestFailure = {
  id: 3,
  provider_id: 'fixture',
  sync_run_id: 4,
  native_id: 'native-record-3',
  stage: 'normalize',
  error: 'boom',
  raw_payload: {},
  created_at: '2026-01-01T00:00:00Z',
  resolved_at: null,
}

const archiveSettings: ArchiveSettings = {
  raw_payload_retention_days: 90,
  success_run_retention_days: 30,
  failure_run_retention_days: 180,
  image_cache_enabled: true,
  image_cache_configured_enabled: true,
  backup_supported: true,
  storage: { raw_payload_bytes: 0, image_cache_bytes: 0, database_bytes: 0 },
}

async function settle(): Promise<void> {
  await Promise.resolve()
  await nextTick()
}

beforeEach(() => {
  mocks.archiveSettings.mockResolvedValue(archiveSettings)
  mocks.ingestFailures.mockImplementation(() => ({
    next: vi.fn().mockResolvedValue({ items: [failure], done: true }),
  }))
  mocks.updateArchiveSettings.mockResolvedValue(archiveSettings)
})

afterEach(() => {
  readonlyAccess.value = false
  vi.clearAllMocks()
})

describe('read-only access', () => {
  it('hides the resolution queue decisions and stops the shortcuts firing', async () => {
    readonlyAccess.value = true
    const wrapper = mount(Resolution)
    await settle()

    expect(wrapper.text()).toContain('Proposed')
    expect(wrapper.text()).toContain('Merged “Copy” into “Kept”')
    expect(wrapper.findAll('button').map((b) => b.text())).not.toContain('Not the same')
    expect(wrapper.findAll('button').map((b) => b.text())).not.toContain('Undo')
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'c' }))
    await settle()
    expect(decide).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('keeps failure payloads and their request operator-only', async () => {
    readonlyAccess.value = true
    const wrapper = mount(IngestFailures)
    await settle()

    expect(wrapper.text()).toContain('Only for the owner')
    expect(wrapper.text()).not.toContain('boom')
    expect(wrapper.text()).not.toContain('Try again')
    expect(mocks.ingestFailures).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('keeps write controls hidden while access is unknown', async () => {
    readonlyAccess.value = undefined
    const wrapper = mount(IngestFailures)
    await settle()

    expect(wrapper.text()).toContain('Only for the owner')
    expect(wrapper.text()).not.toContain('Try again')
    expect(mocks.ingestFailures).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('tries a failed record again on request, once', async () => {
    replay.mockResolvedValueOnce({ queued: true })
    const wrapper = mount(IngestFailures)
    await settle()
    const button = wrapper.get('button')
    expect(button.text()).toBe('Try again')
    await button.trigger('click')
    await settle()
    expect(replay).toHaveBeenCalledExactlyOnceWith(3)
    expect(wrapper.text()).toContain('Waiting for another try.')
    expect(button.attributes('disabled')).toBeDefined()
    wrapper.unmount()
  })

  it('says why a record could not be retried', async () => {
    readonlyAccess.value = false
    replay.mockRejectedValueOnce(new Error('The provider is not installed'))
    const wrapper = mount(IngestFailures)
    await settle()
    await wrapper.get('button').trigger('click')
    await settle()
    expect(wrapper.text()).toContain('The provider is not installed')
    expect(wrapper.text()).toContain('boom')
    wrapper.unmount()
  })
})

describe('settings', () => {
  it('lets a read-only visitor choose light or dark, which no other browser sees', async () => {
    readonlyAccess.value = true
    const wrapper = mount(Settings)
    await wrapper.get('input[name="theme"][value="light"]').setValue()
    expect(document.documentElement.dataset['theme']).toBe('light')
    expect(mocks.updateArchiveSettings).not.toHaveBeenCalled()

    theme.value = ''
    await nextTick()
    expect(wrapper.get<HTMLInputElement>('input[name="theme"][value=""]').element.checked).toBe(true)
  })

  it('locks a server-disabled image cache and omits it when saving retention', async () => {
    readonlyAccess.value = false
    const disabledSettings = {
      ...archiveSettings,
      image_cache_enabled: false,
      image_cache_configured_enabled: false,
    }
    mocks.archiveSettings.mockResolvedValueOnce(disabledSettings)
    mocks.updateArchiveSettings.mockResolvedValueOnce(disabledSettings)

    const wrapper = mount(Settings)
    await settle()

    const checkbox = wrapper.get('input[type="checkbox"]').element as HTMLInputElement
    expect(checkbox.disabled).toBe(true)
    expect(checkbox.checked).toBe(false)
    expect(wrapper.text()).toContain('Set image_cache_enabled: true')

    await wrapper.findAll('input[type="number"]')[2]!.setValue(37)
    await wrapper.get('form').trigger('submit')
    await settle()

    expect(mocks.updateArchiveSettings).toHaveBeenCalledWith({
      raw_payload_retention_days: 37,
      success_run_retention_days: 30,
      failure_run_retention_days: 180,
    })
    expect(wrapper.text()).toContain('Saved.')
    wrapper.unmount()
  })

  it('gives sizes in units people know, also beyond a gigabyte', async () => {
    mocks.archiveSettings.mockResolvedValueOnce({
      ...archiveSettings,
      storage: { raw_payload_bytes: 512, image_cache_bytes: 54_321_000, database_bytes: 1_240_000_000 },
    })
    const wrapper = mount(Settings)
    await settle()
    expect(wrapper.findAll('dd').map((size) => size.text())).toEqual(['1.2 GB', '512 bytes', '54.3 MB'])
    wrapper.unmount()
  })
})
