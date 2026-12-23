import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { afterEach, describe, expect, it } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'

import YearHeatmap from '../YearHeatmap.vue'

const FEBRUARY_THIRD = /February.*: 4 entries$/
const JANUARY_FIFTH = /January.*: 1 entry/

const router = createRouter({
  history: createMemoryHistory(),
  routes: [{ path: '/log', name: 'log', component: { template: '<p />' } }],
})

function show(props: Partial<InstanceType<typeof YearHeatmap>['$props']> = {}) {
  return mount(YearHeatmap, {
    attachTo: document.body,
    global: { plugins: [router] },
    props: {
      year: '2026',
      counts: new Map([['2026-01-05', 1], ['2026-02-03', 4], ['2025-12-31', 9]]),
      today: '2026-02-10',
      ...props,
    },
  })
}

enableAutoUnmount(afterEach)

describe('year heatmap', () => {
  it('links each day up to today to its entries, and names it', () => {
    const wrapper = show({ query: { parts: 'all' } })
    const days = wrapper.findAll('a.square')

    expect(days).toHaveLength(31 + 10)
    const day = wrapper.get('[data-day="2026-02-03"]')
    expect(day.attributes('href')).toBe('/log?parts=all&from=2026-02-03&to=2026-02-03')
    expect(day.attributes('aria-label')).toMatch(FEBRUARY_THIRD)
  })

  it('is one tab stop whose days the arrow keys move between', async () => {
    const wrapper = show()
    const stops = () => wrapper.findAll('a.square[tabindex="0"]').map((day) => day.attributes('data-day'))
    expect(stops()).toEqual(['2026-02-10'])

    const press = async (key: string) => {
      await wrapper.get('a.square[tabindex="0"]').trigger('keydown', { key })
      await flushPromises()
      return (document.activeElement as HTMLElement).dataset.day
    }
    expect(await press('ArrowLeft')).toBe('2026-02-03')
    expect(await press('ArrowUp')).toBe('2026-02-02')
    expect(await press('Home')).toBe('2026-01-01')
    expect(stops()).toEqual(['2026-01-01'])
    expect(await press('ArrowUp')).toBe('2026-01-01')
    expect(await press('End')).toBe('2026-02-10')
    expect(await press('ArrowRight')).toBe('2026-02-10')
  })

  it('spells out the day pointed at', async () => {
    const wrapper = show()
    await wrapper.get('[data-day="2026-01-05"]').trigger('pointerenter')
    expect(wrapper.get('.year__foot').text()).toMatch(JANUARY_FIFTH)
  })

  it('has every month in a table, without other years', () => {
    const rows = show().findAll('tbody tr').map((row) => row.findAll('th, td').map((cell) => cell.text()))
    expect(rows).toEqual([['January', '1', '1'], ['February', '4', '1']])
  })
})
