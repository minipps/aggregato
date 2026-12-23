import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'

import type { SyncRun } from '@/api/types'

import SyncProgress from '../SyncProgress.vue'

const run: SyncRun = {
  id: 7,
  provider_id: 'fixture',
  lineage_id: 'lineage',
  attempt: 1,
  mode: 'incremental',
  status: 'running',
  phase: 'fetching',
  started_at: '2026-08-11T12:00:00Z',
  updated_at: '2026-08-11T12:00:01Z',
  items_seen: 4,
  items_written: 3,
  items_failed: 1,
  progress_total: 10,
  progress_percent: 40,
  checkpoint_count: 2,
}

describe('SyncProgress', () => {
  it('measures a sync whose total is known', () => {
    const wrapper = mount(SyncProgress, { props: { run } })
    expect(wrapper.text()).toBe('Fetching records · 40% of 10 records')
    expect(wrapper.get('progress').attributes('value')).toBe('40')
  })

  it('counts what has arrived when it is not', () => {
    const wrapper = mount(SyncProgress, { props: { run: { ...run, progress_total: null, progress_percent: null } } })
    expect(wrapper.text()).toBe('Fetching records · 4 records so far')
    expect(wrapper.get('progress').attributes('value')).toBeUndefined()
  })

  it('announces each step, but not every record', () => {
    const wrapper = mount(SyncProgress, { props: { run } })
    expect(wrapper.get('[role="status"]').text()).toBe('Fetching records')
    expect(wrapper.find('[aria-live]').exists()).toBe(false)
  })
})
