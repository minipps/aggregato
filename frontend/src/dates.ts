/** Calendar days: the one a log entry belongs under, and the UTC ones the API counts by. */

import type { LoggedPrecision } from '@/api/types'

export interface LoggedDay {
  /** Equal for entries of the same day, or of the same month or year where no more is known. */
  key: string
  label: string
}

const DAY_MS = 24 * 60 * 60 * 1000
const ISO_DATE = /^(\d{4})-(\d{2})-(\d{2})/

function calendarDate(date: Date): string {
  const [year, month, day] = [date.getFullYear(), date.getMonth() + 1, date.getDate()]
  return [String(year).padStart(4, '0'), String(month).padStart(2, '0'), String(day).padStart(2, '0')].join('-')
}

/** An ISO date in the viewer's own language. */
export function writtenDate(date: string, options: Intl.DateTimeFormatOptions): string {
  // Midday in UTC, read in UTC: no time zone can move it to a neighbouring date.
  return new Intl.DateTimeFormat(undefined, { ...options, timeZone: 'UTC' }).format(new Date(`${date}T12:00:00Z`))
}

/** The UTC day `offset` days from now, as the statistics and the log's date filters see it. */
export function utcDay(offset = 0, now = new Date()): string {
  return new Date(now.getTime() + offset * DAY_MS).toISOString().slice(0, 10)
}

/** The API's inclusive bounds for whole UTC days, either of them open when left empty. */
export function dayBounds(from: string, to: string): { from?: string; to?: string } {
  return {
    ...(from === '' ? {} : { from: `${from}T00:00:00Z` }),
    ...(to === '' ? {} : { to: `${to}T23:59:59.999999Z` }),
  }
}

const UNITS: [Intl.RelativeTimeFormatUnit, number][] = [
  ['day', DAY_MS],
  ['hour', 60 * 60 * 1000],
  ['minute', 60 * 1000],
]

/** "2 hours ago", "in 5 minutes", or "now" within the same minute. */
export function fromNow(at: string, now = new Date()): string {
  const distance = new Date(at).getTime() - now.getTime()
  const [unit, length] = UNITS.find(([, size]) => Math.abs(distance) >= size) ?? ['second', Infinity]
  return new Intl.RelativeTimeFormat(undefined, { numeric: 'auto' }).format(Math.trunc(distance / length), unit)
}

/** How long something took: "40 sec", "3 min". */
export function lasted(from: string, to: string): string {
  const seconds = Math.max(0, Math.round((new Date(to).getTime() - new Date(from).getTime()) / 1000))
  const [value, unit] = seconds < 90 ? [seconds, 'second'] : [Math.round(seconds / 60), 'minute']
  return new Intl.NumberFormat(undefined, { style: 'unit', unit, unitDisplay: 'short' }).format(value)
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
    return { key: date.slice(0, 7), label: writtenDate(date, { month: 'long', year: 'numeric' }) }
  }

  const today = calendarDate(now)
  const yesterday = calendarDate(new Date(now.getFullYear(), now.getMonth(), now.getDate() - 1))
  if (date === today) return { key: date, label: 'Today' }
  if (date === yesterday) return { key: date, label: 'Yesterday' }
  const thisYear = date.slice(0, 4) === today.slice(0, 4)
  return {
    key: date,
    label: writtenDate(date, {
      weekday: 'long',
      day: 'numeric',
      month: 'long',
      ...(thisYear ? {} : { year: 'numeric' }),
    }),
  }
}
