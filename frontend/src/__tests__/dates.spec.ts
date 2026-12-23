import { describe, expect, it } from 'vitest'

import { loggedDay } from '../dates'

/** Local time on purpose: "today" is the viewer's. */
const NOW = new Date(2026, 0, 1, 0, 30)

function local(year: number, month: number, day: number, hour: number): string {
  return new Date(year, month - 1, day, hour).toISOString()
}

describe('the day an entry belongs under', () => {
  it('names today and yesterday by the viewer’s calendar, across a new year', () => {
    expect(loggedDay(local(2026, 1, 1, 0), 'exact', NOW).label).toBe('Today')
    expect(loggedDay(local(2025, 12, 31, 23), 'exact', NOW).label).toBe('Yesterday')
    expect(loggedDay('2026-01-01T00:00:00Z', 'day', NOW).label).toBe('Today')
  })

  it('leaves out the year only while it is the current one', () => {
    expect(loggedDay('2026-03-14T00:00:00Z', 'day', NOW).label).toBe('Saturday, March 14')
    expect(loggedDay('2020-03-14T00:00:00Z', 'day', NOW).label).toBe('Saturday, March 14, 2020')
  })

  it('claims no more than the source stated', () => {
    expect(loggedDay('2026-03-01T00:00:00Z', 'month', NOW)).toEqual({ key: '2026-03', label: 'March 2026' })
    expect(loggedDay('2026-01-01T00:00:00Z', 'year', NOW)).toEqual({ key: '2026', label: '2026' })
    expect(loggedDay('2026-01-01T00:00:00Z', 'unknown', NOW).label).toBe('Date unknown')
    expect(loggedDay('not a date', 'exact', NOW).label).toBe('Date unknown')
  })
})
