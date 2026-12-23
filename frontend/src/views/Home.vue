<script setup lang="ts">
/** The start page: what is playing, how the last days went, and what was logged last. */

import { computed, watch } from 'vue'

import { health, statsSummary, works } from '@/api/client'
import { providerName } from '@/api/providerNames'
import { readonlyAccess } from '@/api/session'
import { useSyncStream } from '@/api/syncStream'
import type { ProviderHealth, SyncRun } from '@/api/types'
import { usePaged, useRequest } from '@/api/useApi'
import AppIcon from '@/components/AppIcon.vue'
import ColumnChart from '@/components/ColumnChart.vue'
import EmptyState from '@/components/EmptyState.vue'
import ErrorState from '@/components/ErrorState.vue'
import LoadingState from '@/components/LoadingState.vue'
import NowPlaying from '@/components/NowPlaying.vue'
import WorkGrid from '@/components/WorkGrid.vue'
import { dayBounds, utcDay, writtenDate } from '@/dates'
import { counted } from '@/labels'

const DAYS = 7
/** Fills whole rows at every width the grid below has. */
const RECENT_WORKS = 12

const recent = usePaged(() => works({ sort: 'last_logged_at', limit: RECENT_WORKS }))
const status = useRequest(health)
const sync = useSyncStream()

/** The last days together with the same number before them, to compare. */
const activity = useRequest(async () => {
  const today = utcDay()
  const { by_period: counts } = await statsSummary({ period: 'day', ...dayBounds(utcDay(1 - 2 * DAYS), today) })
  const byDay = new Map(counts.map(({ period, count }) => [period, count]))
  const span = (first: number) =>
    Array.from({ length: DAYS }, (_, index) => {
      const day = utcDay(first + index)
      return { day, count: byDay.get(day) ?? 0 }
    })
  return { today, days: span(1 - DAYS), before: span(1 - 2 * DAYS) }
})

const sum = (days: { count: number }[]): number => days.reduce((total, { count }) => total + count, 0)
const total = computed(() => sum(activity.data.value?.days ?? []))
const difference = computed(() => total.value - sum(activity.data.value?.before ?? []))
const columns = computed(() =>
  (activity.data.value?.days ?? []).map(({ day, count }) => ({
    key: day,
    label: day === activity.data.value?.today ? 'Today' : writtenDate(day, { weekday: 'short' }),
    name: writtenDate(day, { weekday: 'long', day: 'numeric', month: 'long' }),
    count,
    to: { name: 'log', query: { from: day, to: day } },
  })),
)

const running = computed(() => sync.snapshot.value?.runs.filter((run) => run.status === 'running') ?? [])
const connected = computed(() => (status.data.value?.providers ?? []).filter((one) => one.status !== 'disabled'))
const failing = computed(() =>
  connected.value.filter((one) => one.status === 'degraded' || one.status === 'misconfigured'),
)

// A finished run may have brought entries, and settled whether its provider works.
watch(() => running.value.map(({ id }) => id), (now, before) => {
  if (before.some((id) => !now.includes(id))) {
    void Promise.all([activity.reload(), recent.restart(), status.reload()])
  }
})

function names(list: ProviderHealth[]): string {
  return list.map(({ id }) => providerName(id ?? 'unknown')).join(', ')
}

function progress(run: SyncRun): string {
  const name = providerName(run.provider_id)
  return typeof run.progress_percent === 'number' ? `${name} ${run.progress_percent}%` : name
}
</script>

<template>
  <section>
    <h1 class="visually-hidden">Home</h1>

    <p v-if="failing.length" class="note note--warn notice">
      <span>{{ names(failing) }} {{ failing.length === 1 ? 'needs' : 'need' }} attention, so new entries may be missing.</span>
      <RouterLink :to="{ name: 'providers' }">Review providers</RouterLink>
    </p>
    <p v-if="running.length" class="syncing">
      <AppIcon name="refresh" />
      <RouterLink :to="{ name: 'sync-history' }">Syncing {{ running.map(progress).join(', ') }}</RouterLink>
    </p>

    <div class="now">
      <NowPlaying />
      <section class="card week" aria-labelledby="week-heading">
        <div class="week__sum">
          <h2 id="week-heading">Last {{ DAYS }} days</h2>
          <template v-if="activity.data.value">
            <p class="metric">{{ total.toLocaleString() }}</p>
            <p>{{ total === 1 ? 'entry' : 'entries' }} logged</p>
            <p class="muted">
              <template v-if="difference === 0">As many as in the {{ DAYS }} days before</template>
              <template v-else>
                {{ Math.abs(difference).toLocaleString() }} {{ difference > 0 ? 'more' : 'fewer' }} than in the
                {{ DAYS }} days before
              </template>
            </p>
          </template>
        </div>
        <ColumnChart v-if="activity.data.value" class="week__days" :columns="columns" title="Entries on each day" />
        <ErrorState v-else-if="activity.error.value" :problem="activity.error.value" retryable @retry="activity.reload()" />
        <LoadingState v-else label="Counting…" />
      </section>
    </div>

    <section class="recent" aria-labelledby="recent-heading">
      <header class="recent__head">
        <h2 id="recent-heading">Recently logged</h2>
        <RouterLink v-if="recent.items.value.length" :to="{ name: 'log' }">Open the log</RouterLink>
      </header>
      <ErrorState v-if="recent.error.value" :problem="recent.error.value" retryable @retry="recent.loadMore()" />
      <WorkGrid v-else-if="recent.items.value.length" class="recent__works" :works="recent.items.value" />
      <LoadingState v-else-if="recent.loading.value || status.loading.value" label="Loading works…" />
      <EmptyState
        v-else-if="connected.length"
        title="Nothing logged yet"
        :detail="`Entries appear here once ${counted(connected.length, 'provider')} finished syncing.`"
      />
      <EmptyState
        v-else
        title="Nothing is connected yet"
        detail="Connect a platform you use, and what you logged there appears here."
      >
        <p v-if="readonlyAccess === false"><RouterLink :to="{ name: 'providers' }">Set up a provider</RouterLink></p>
      </EmptyState>
    </section>
  </section>
</template>

<style scoped>
.notice {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  gap: var(--space-1) var(--space-4);
  max-width: none;
  margin: 0;
}

.notice > * {
  margin: 0;
}

.syncing {
  display: flex;
  align-items: center;
  margin: 0;
  gap: var(--space-2);
  color: var(--text-muted);
}

/* One card takes the row while nothing plays, two share it. */
.now {
  display: flex;
  flex-wrap: wrap;
  gap: var(--gap);
}

.now > * {
  flex: 1 1 24rem;
  min-width: 0;
}

.week {
  flex-flow: row wrap;
  align-items: end;
  justify-content: space-between;
  gap: var(--space-4) var(--space-8);
}

.week__sum {
  flex: 1 0 11rem;
}

.week__sum .metric {
  margin: var(--space-3) 0 var(--space-1);
}

.week__days {
  flex: 2 1 18rem;
  max-width: 40rem;
}

.recent__head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: var(--space-4);
}

ul.recent__works {
  grid-template-columns: repeat(6, minmax(0, 1fr));
}

@media (max-width: 64rem) {
  ul.recent__works {
    grid-template-columns: repeat(4, minmax(0, 1fr));
  }
}

@media (max-width: 40rem) {
  ul.recent__works {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }
}
</style>
