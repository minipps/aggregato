import { mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import FilterBar from '../FilterBar.vue'

function show(props: { search?: string; active?: number } = {}) {
  return mount(FilterBar, { props: { search: '', active: 0, placeholder: 'Search titles', ...props } })
}

describe('filter bar', () => {
  beforeEach(() => { vi.useFakeTimers() })
  afterEach(() => { vi.useRealTimers() })

  it('searches once the typing pauses, and at once on Enter', async () => {
    const wrapper = show()
    const field = wrapper.get('input')
    await field.setValue('du')
    vi.advanceTimersByTime(200)
    await field.setValue('dune ')
    vi.advanceTimersByTime(200)
    expect(wrapper.emitted('update:search')).toBeUndefined()
    vi.advanceTimersByTime(200)
    expect(wrapper.emitted('update:search')).toEqual([['dune']])

    await wrapper.setProps({ search: 'dune' })
    await field.setValue('alien')
    await wrapper.trigger('submit')
    expect(wrapper.emitted('update:search')).toEqual([['dune'], ['alien']])
    vi.advanceTimersByTime(1000)
  })

  it('searches for nothing after the page was left', async () => {
    const wrapper = show()
    await wrapper.get('input').setValue('dune')
    wrapper.unmount()
    vi.advanceTimersByTime(1000)
    expect(wrapper.emitted('update:search')).toBeUndefined()
  })

  it('offers to clear only what is set, and says how many filters are in use', async () => {
    const wrapper = show()
    expect(wrapper.find('.bar__clear').exists()).toBe(false)
    await wrapper.setProps({ active: 2 })
    expect(wrapper.get('.bar__toggle').text()).toContain('2 in use')
    await wrapper.get('.bar__clear').trigger('click')
    expect(wrapper.emitted('clear')).toHaveLength(1)
  })
})
