import { describe, expect, it } from 'vitest'

import { dayBounds, fromNow, loggedDay, utcDay } from '../dates'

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

describe('the days the API counts by', () => {
  it('are UTC days, across a new year', () => {
    const now = new Date('2026-01-01T00:30:00Z')
    expect([utcDay(0, now), utcDay(-1, now), utcDay(31, now)]).toEqual(['2026-01-01', '2025-12-31', '2026-02-01'])
  })

  it('are whole, and open where no day is given', () => {
    expect(dayBounds('2026-01-01', '2026-01-31')).toEqual({
      from: '2026-01-01T00:00:00Z',
      to: '2026-01-31T23:59:59.999999Z',
    })
    expect(dayBounds('', '2026-01-31')).toEqual({ to: '2026-01-31T23:59:59.999999Z' })
    expect(dayBounds('', '')).toEqual({})
  })
})

describe('time from now', () => {
  it('uses the largest whole unit, in both directions', () => {
    const now = new Date('2026-05-10T12:00:00Z')
    const at = (iso: string) => fromNow(iso, now)
    expect(at('2026-05-10T11:59:30Z')).toBe('now')
    expect(at('2026-05-10T10:01:00Z')).toBe('1 hour ago')
    expect(at('2026-05-10T12:45:00Z')).toBe('in 45 minutes')
    expect(at('2026-05-09T11:00:00Z')).toBe('yesterday')
    expect(at('2026-04-20T12:00:00Z')).toBe('20 days ago')
  })
})
