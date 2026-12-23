import { describe, expect, it } from 'vitest'

import { calendarWeeks, levelsFor } from '../heatmap'

describe('calendarWeeks', () => {
  it('lays a year out as aligned Monday-start weeks', () => {
    // 2021-01-01 was a Friday, so the first column carries four blanks before it.
    const weeks = calendarWeeks('2021', new Map(), () => 0)
    expect(weeks[0]?.slice(0, 4)).toEqual([null, null, null, null])
    expect(weeks[0]?.[4]?.day).toBe('2021-01-01')
    expect(weeks.every((week) => week.length === 7)).toBe(true)
    expect(weeks.flat().filter(Boolean)).toHaveLength(365)
    expect(calendarWeeks('2024', new Map(), () => 0).flat().filter(Boolean)).toHaveLength(366)
  })

  it('gives each day the level of its own count', () => {
    const counts = new Map([['2021-01-02', 3]])
    const days = calendarWeeks('2021', counts, (count) => count + 1).flat()
    expect(days.find((cell) => cell?.day === '2021-01-01')).toEqual({ day: '2021-01-01', count: 0, level: 1 })
    expect(days.find((cell) => cell?.day === '2021-01-02')).toEqual({ day: '2021-01-02', count: 3, level: 4 })
  })
})

describe('levelsFor', () => {
  it('spreads the active days over four levels and keeps empty days apart', () => {
    const level = levelsFor([0, 1, 2, 3, 4, 5, 6, 7, 8])
    expect([0, 1, 4, 6, 8].map(level)).toEqual([0, 1, 2, 3, 4])
  })

  it('is not flattened by one day that stands far out', () => {
    const level = levelsFor([1, 2, 4, 6, 9, 1000])
    expect([1, 9, 1000].map(level)).toEqual([1, 3, 4])
  })

  it('has one level when every active day is the same', () => {
    expect(levelsFor([2, 2, 2])(2)).toBe(1)
    expect(levelsFor([])(0)).toBe(0)
  })
})
