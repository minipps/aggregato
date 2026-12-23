<script setup lang="ts">
/** What was logged in one year, or in all of them: when, what, by whom, and from where. */

import { computed, ref, watch } from 'vue'

import { statsSummary, topStats } from '@/api/client'
import { providerName } from '@/api/providerNames'
import type { MediaType, TopStat } from '@/api/types'
import { useRequest, type Request } from '@/api/useApi'
import EmptyState from '@/components/EmptyState.vue'
import ErrorState from '@/components/ErrorState.vue'
import LoadingState from '@/components/LoadingState.vue'
import PartsSelect from '@/components/PartsSelect.vue'
import RankedList, { type RankedItem } from '@/components/RankedList.vue'
import YearHeatmap from '@/components/YearHeatmap.vue'
import { dayBounds, utcDay } from '@/dates'
import { useAddressFilters } from '@/filters'
import { MEDIA_TYPES, counted } from '@/labels'

const ALL = 'all'
const today = utcDay()

const { filters } = useAddressFilters({ year: '', parts: '' }, () => {
  void Promise.all([days.reload(), works.reload(), creators.reload()])
})
watch(() => filters.parts, () => void years.reload())

/** Shown until a year is chosen: this one, or the last one with entries. */
const latest = ref(today.slice(0, 4))
const chosen = computed(() => filters.year || latest.value)

function query(): { from?: string; to?: string; include_subunits: boolean } {
  const bounds = chosen.value === ALL ? {} : dayBounds(`${chosen.value}-01-01`, `${chosen.value}-12-31`)
  return { ...bounds, include_subunits: filters.parts !== '' }
}

const years = useRequest(() => statsSummary({ period: 'year', include_subunits: filters.parts !== '' }))
const days = useRequest(async () => {
  const year = chosen.value
  // All years together are already there: the choice of years is made from them.
  return year === ALL ? undefined : { year, summary: await statsSummary({ period: 'day', ...query() }) }
})
const works = useRequest(() => topStats('work', query()))
const creators = useRequest(() => topStats('creator', query()))

const active = computed(() =>
  (years.data.value?.by_period ?? []).toSorted((a, b) => b.period.localeCompare(a.period)),
)
const offered = computed(() => {
  const found = active.value.map(({ period }) => period)
  if (chosen.value !== ALL && !found.includes(chosen.value)) found.push(chosen.value)
  return found.toSorted((a, b) => b.localeCompare(a))
})
watch(active, ([newest]) => {
  if (filters.year !== '' || !newest || active.value.some(({ period }) => period === latest.value)) return
  latest.value = newest.period
  void Promise.all([days.reload(), works.reload(), creators.reload()])
})

/** Its own year comes with the summary, so that a heading never names another one's numbers. */
const shown = computed(() => {
  if (chosen.value !== ALL) return days.data.value
  return years.data.value && { year: ALL, summary: years.data.value }
})
const source = computed<Request<unknown>>(() => (chosen.value === ALL ? years : days))
const counts = computed(() => new Map((shown.value?.summary.by_period ?? []).map((one) => [one.period, one.count])))

const logQuery = computed(() => (filters.parts === '' ? {} : { parts: filters.parts }))
const spanQuery = computed(() =>
  chosen.value === ALL ? logQuery.value : { ...logQuery.value, from: `${chosen.value}-01-01`, to: `${chosen.value}-12-31` },
)

const byYear = computed<RankedItem[]>(() =>
  active.value.map(({ period, count }) => ({
    key: period,
    label: period,
    count,
    to: { name: 'stats', query: { ...logQuery.value, year: period } },
  })),
)
const byType = computed<RankedItem[]>(() =>
  largestFirst(shown.value?.summary.by_media_type).map(([type, count]) => ({
    key: type,
    label: MEDIA_TYPES[type as MediaType].many,
    type: type as MediaType,
    count,
    to: { name: 'log', query: { ...spanQuery.value, type } },
  })),
)
const byProvider = computed<RankedItem[]>(() =>
  largestFirst(shown.value?.summary.by_provider).map(([provider, count]) => ({
    key: provider,
    label: providerName(provider),
    count,
    to: { name: 'log', query: { ...spanQuery.value, provider } },
  })),
)

function largestFirst(numbers: Record<string, number> | undefined): [string, number][] {
  return Object.entries(numbers ?? {}).toSorted(([, a], [, b]) => b - a)
}

function ranked(items: TopStat[] | undefined, page: 'work' | 'creator'): RankedItem[] {
  return (items ?? []).map(({ id, label, count, media_type: type, image }) => ({
    key: id,
    label,
    count,
    type,
    image,
    to: { name: page, params: { id } },
  }))
}
</script>

<template>
  <section>
    <header class="page-head">
      <h1>Stats</h1>
      <form class="choices" @submit.prevent>
        <div class="field">
          <label for="stats-year">Time</label>
          <select id="stats-year" :value="chosen" @change="filters.year = ($event.target as HTMLSelectElement).value">
            <option v-for="year in offered" :key="year" :value="year">{{ year }}</option>
            <option :value="ALL">All years</option>
          </select>
        </div>
        <PartsSelect v-model="filters.parts" />
      </form>
    </header>

    <ErrorState
      v-if="source.error.value"
      :problem="source.error.value"
      retryable
      @retry="source.reload()"
    />
    <LoadingState v-else-if="!shown" label="Counting…" />
    <EmptyState v-else-if="years.data.value?.total_entries === 0" title="Nothing to count yet" detail="Statistics appear after the first sync." />
    <template v-else>
      <section class="card" aria-labelledby="activity-heading">
        <h2 id="activity-heading">{{ shown.year === ALL ? 'All years' : shown.year }}</h2>
        <p class="total">
          <span class="metric">{{ shown.summary.total_entries.toLocaleString() }}</span>
          {{ shown.summary.total_entries === 1 ? 'entry' : 'entries' }}
          <template v-if="shown.year !== ALL">on {{ counted(counts.size, 'day') }}</template>
        </p>
        <RankedList v-if="shown.year === ALL" :items="byYear" />
        <YearHeatmap v-else :year="shown.year" :counts="counts" :today="today" :query="logQuery" />
      </section>

      <div class="pair">
        <section class="card" aria-labelledby="works-heading">
          <h2 id="works-heading">Most logged works</h2>
          <ErrorState v-if="works.error.value" :problem="works.error.value" retryable @retry="works.reload()" />
          <LoadingState v-else-if="works.loading.value" label="Loading works…" />
          <RankedList v-else-if="works.data.value?.items.length" :items="ranked(works.data.value.items, 'work')" covers />
          <p v-else class="muted">Nothing logged in this time.</p>
        </section>
        <section class="card" aria-labelledby="creators-heading">
          <h2 id="creators-heading">Most logged creators</h2>
          <ErrorState v-if="creators.error.value" :problem="creators.error.value" retryable @retry="creators.reload()" />
          <LoadingState v-else-if="creators.loading.value" label="Loading creators…" />
          <RankedList v-else-if="creators.data.value?.items.length" :items="ranked(creators.data.value.items, 'creator')" />
          <p v-else class="muted">Nothing logged in this time.</p>
        </section>
      </div>

      <div v-if="byType.length" class="pair">
        <section class="card" aria-labelledby="types-heading">
          <h2 id="types-heading">By type</h2>
          <RankedList :items="byType" />
        </section>
        <section class="card" aria-labelledby="providers-heading">
          <h2 id="providers-heading">By provider</h2>
          <RankedList :items="byProvider" />
        </section>
      </div>
      <p class="muted">Days and years are counted in UTC. What several providers logged at the same time counts once.</p>
    </template>
  </section>
</template>

<style scoped>
.choices {
  display: flex;
  flex-wrap: wrap;
  gap: var(--space-3);
}

.total .metric {
  margin-right: var(--space-1);
}

.pair {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 24rem), 1fr));
  gap: var(--gap);
}

.pair > .card > h2 {
  margin-bottom: var(--space-2);
}
</style>
