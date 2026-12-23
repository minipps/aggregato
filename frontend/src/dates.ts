/** The day a log entry belongs under, as exactly as its source stated it. */

import type { LoggedPrecision } from '@/api/types'

export interface LoggedDay {
  /** Equal for entries of the same day, or of the same month or year where no more is known. */
  key: string
  label: string
}

const ISO_DATE = /^(\d{4})-(\d{2})-(\d{2})/

function calendarDate(date: Date): string {
  const [year, month, day] = [date.getFullYear(), date.getMonth() + 1, date.getDate()]
  return [String(year).padStart(4, '0'), String(month).padStart(2, '0'), String(day).padStart(2, '0')].join('-')
}

function written(date: string, options: Intl.DateTimeFormatOptions): string {
  // Midday in UTC, read in UTC: no time zone can move it to a neighbouring date.
  return new Intl.DateTimeFormat(undefined, { ...options, timeZone: 'UTC' }).format(new Date(`${date}T12:00:00Z`))
}

/**
 * An exact time is a moment, so it falls on a day of the viewer's own calendar. Anything less exact
 * is a date the platform wrote down, and keeps it whatever the viewer's time zone.
 */
export function loggedDay(at: string, precision: LoggedPrecision, now = new Date()): LoggedDay {
  const instant = new Date(at)
  const date = precision === 'exact' && !Number.isNaN(instant.getTime())
    ? calendarDate(instant)
    : ISO_DATE.exec(at)?.[0]
  if (date === undefined || precision === 'unknown') return { key: 'unknown', label: 'Date unknown' }
  if (precision === 'year') return { key: date.slice(0, 4), label: date.slice(0, 4) }
  if (precision === 'month') {
    return { key: date.slice(0, 7), label: written(date, { month: 'long', year: 'numeric' }) }
  }

  const today = calendarDate(now)
  const yesterday = calendarDate(new Date(now.getFullYear(), now.getMonth(), now.getDate() - 1))
  if (date === today) return { key: date, label: 'Today' }
  if (date === yesterday) return { key: date, label: 'Yesterday' }
  const thisYear = date.slice(0, 4) === today.slice(0, 4)
  return {
    key: date,
    label: written(date, {
      weekday: 'long',
      day: 'numeric',
      month: 'long',
      ...(thisYear ? {} : { year: 'numeric' }),
    }),
  }
}
