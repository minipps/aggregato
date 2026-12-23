<script setup lang="ts">
/**
 * A year of entries, one square a day, each leading to that day in the log.
 *
 * The squares are one stop for the Tab key; the arrow keys move between days. The day pointed at or
 * focused is spelled out below, and a table gives every month without either.
 */
import { computed, nextTick, onMounted, ref, useTemplateRef, watch } from 'vue'
import type { LocationQueryRaw } from 'vue-router'

import { writtenDate } from '@/dates'
import { counted } from '@/labels'
import { calendarWeeks, levelsFor } from './heatmap'

const props = defineProps<{
  year: string
  /** Entries by ISO date. */
  counts: Map<string, number>
  /** The current ISO date. Later days are drawn, and lead nowhere. */
  today: string
  /** Filters for the log besides the day, so that it lists what was counted. */
  query?: LocationQueryRaw
}>()

const squares = useTemplateRef('squares')
const scroller = useTemplateRef('scroller')
const days = computed(() => new Map([...props.counts].filter(([day]) => day.startsWith(props.year))))
const weeks = computed(() => calendarWeeks(props.year, days.value, levelsFor(days.value.values())))
const lastDay = computed(() => (props.today < `${props.year}-12-31` ? props.today : `${props.year}-12-31`))
const current = ref(lastDay.value)
const pointed = ref<string>()
watch(() => props.year, () => {
  current.value = lastDay.value
  void nextTick(showLatest)
})
onMounted(showLatest)

/** Where the year is wider than the screen, start with its latest days. */
function showLatest(): void {
  const day = squares.value?.querySelector<HTMLElement>(`[data-day="${lastDay.value}"]`)
  if (scroller.value && day) scroller.value.scrollLeft = day.offsetLeft + day.offsetWidth - scroller.value.clientWidth
}

function described(day: string): string {
  return `${writtenDate(day, { weekday: 'long', day: 'numeric', month: 'long' })}: ${counted(days.value.get(day) ?? 0, 'entry', 'entries')}`
}

const months = computed(() =>
  Array.from({ length: Number(lastDay.value.slice(5, 7)) }, (_, index) => {
    const month = `${props.year}-${String(index + 1).padStart(2, '0')}`
    const inside = [...days.value].filter(([day]) => day.startsWith(month))
    return {
      month,
      name: writtenDate(`${month}-01`, { month: 'long' }),
      entries: inside.reduce((sum, [, count]) => sum + count, 0),
      active: inside.length,
    }
  }),
)

/** The name of a month above the week it starts in. */
function monthLabel(week: ReturnType<typeof calendarWeeks>[number]): string {
  const first = week.find((cell) => cell?.day.endsWith('-01'))
  return first ? writtenDate(first.day, { month: 'short' }) : ''
}

const STEPS: Record<string, number> = { ArrowUp: -1, ArrowDown: 1, ArrowLeft: -7, ArrowRight: 7 }

function move(event: KeyboardEvent): void {
  const target = new Date(`${current.value}T12:00:00Z`)
  const step = STEPS[event.key]
  if (step === undefined && event.key !== 'Home' && event.key !== 'End') return
  event.preventDefault()
  if (step !== undefined) target.setUTCDate(target.getUTCDate() + step)
  const day = event.key === 'Home' ? `${props.year}-01-01` : event.key === 'End' ? lastDay.value : target.toISOString().slice(0, 10)
  if (!day.startsWith(props.year) || day > lastDay.value) return
  current.value = day
  void nextTick(() => squares.value?.querySelector<HTMLElement>(`[data-day="${day}"]`)?.focus())
}
</script>

<template>
  <div class="year">
    <div ref="scroller" class="year__scroll">
      <div
        ref="squares"
        class="year__days"
        role="group"
        :aria-label="`Entries on each day of ${year}. The arrow keys move between days.`"
        :style="{ '--weeks': weeks.length }"
        @keydown="move"
        @pointerleave="pointed = undefined"
        @focusout="pointed = undefined"
      >
        <span
          v-for="(week, index) in weeks"
          :key="`m-${index}`"
          class="year__label"
          :style="{ gridColumn: index + 2, gridRow: 1 }"
          aria-hidden="true"
        >{{ monthLabel(week) }}</span>
        <span class="year__weekdays" aria-hidden="true">
          <span v-for="(name, row) in ['Mon', '', 'Wed', '', 'Fri', '', 'Sun']" :key="row">{{ name }}</span>
        </span>
        <template v-for="(week, index) in weeks" :key="index">
          <template v-for="(cell, row) in week" :key="cell?.day ?? `none-${index}-${row}`">
            <RouterLink
              v-if="cell && cell.day <= lastDay"
              :to="{ name: 'log', query: { ...query, from: cell.day, to: cell.day } }"
              :class="['square', `level-${cell.level}`]"
              :style="{ gridColumn: index + 2, gridRow: row + 2 }"
              :data-day="cell.day"
              :tabindex="cell.day === current ? 0 : -1"
              :aria-label="described(cell.day)"
              @pointerenter="pointed = cell.day"
              @focus="pointed = current = cell.day"
            />
            <span v-else-if="cell" class="square square--later" :style="{ gridColumn: index + 2, gridRow: row + 2 }" />
          </template>
        </template>
      </div>
    </div>
    <div class="year__foot">
      <!-- What the focused square's own name says already. -->
      <p aria-hidden="true">{{ pointed ? described(pointed) : 'Choose a day to open it in the log.' }}</p>
      <p class="year__scale" aria-hidden="true">
        Less
        <span v-for="level in [0, 1, 2, 3, 4]" :key="level" :class="['square', `level-${level}`]" />
        More
      </p>
    </div>
    <details>
      <summary>Show months as a table</summary>
      <table>
        <thead>
          <tr><th scope="col">Month</th><th scope="col">Entries</th><th scope="col">Active days</th></tr>
        </thead>
        <tbody>
          <tr v-for="month in months" :key="month.month">
            <th scope="row">{{ month.name }}</th>
            <td>{{ month.entries.toLocaleString() }}</td>
            <td>{{ month.active }}</td>
          </tr>
        </tbody>
      </table>
    </details>
  </div>
</template>

<style scoped>
.year {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: var(--space-3);
}

.year__scroll {
  position: relative;
  overflow-x: auto;
  padding: 3px;
  margin: -3px;
}

/* One grid for labels and days alike, so that labels stay beside their squares at every width. */
.year__days {
  display: grid;
  grid-template-columns: 2rem repeat(var(--weeks), minmax(0.65rem, 1fr));
  gap: 3px;
  min-width: 46rem;
}

.year__label {
  align-self: end;
  padding-bottom: 0.3rem;
  color: var(--text-muted);
  font-size: var(--size-xs);
  line-height: 1;
  white-space: nowrap;
}

/* Stays beside the days while they scroll under it, up to the edge of the scrolling box. */
.year__weekdays {
  position: sticky;
  left: -3px;
  z-index: 1;
  display: grid;
  grid-row: 2 / span 7;
  grid-column: 1;
  grid-template-rows: subgrid;
  align-items: center;
  margin-left: -3px;
  padding-left: 3px;
  background: var(--surface);
  color: var(--text-muted);
  font-size: var(--size-xs);
  line-height: 1;
}

.square {
  aspect-ratio: 1;
  border-radius: 3px;
  background: color-mix(in srgb, var(--accent) var(--strength, 0%), var(--surface-raised));
}

a.square:hover,
a.square:focus-visible {
  outline: 2px solid var(--focus);
  outline-offset: 1px;
}

.square--later {
  background: none;
  box-shadow: inset 0 0 0 1px var(--border);
}

.level-1 {
  --strength: 28%;
}

.level-2 {
  --strength: 52%;
}

.level-3 {
  --strength: 76%;
}

.level-4 {
  --strength: 100%;
}

.year__foot {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  gap: var(--space-2) var(--space-4);
  color: var(--text-muted);
  font-size: var(--size-sm);
}

.year__scale {
  display: flex;
  align-items: center;
  gap: 3px;
}

.year__scale .square {
  width: 0.8rem;
}

.year table {
  width: auto;
  margin-top: var(--space-2);
}
</style>
