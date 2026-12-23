<script setup lang="ts">
/**
 * Log entries as rows: what, by whom, how it was rated, where from, and when.
 *
 * With `byDay`, rows are gathered under the day they were logged and only add the time. With
 * `deletable`, each live row offers a Delete button that emits the entry; the parent owns
 * confirmation and the request.
 */
import { computed } from 'vue'

import { providerName } from '@/api/providerNames'
import type { Entry } from '@/api/types'
import AppIcon from '@/components/AppIcon.vue'
import CoverArt from '@/components/CoverArt.vue'
import CreatorNames from '@/components/CreatorNames.vue'
import LoggedAt from '@/components/LoggedAt.vue'
import RatingText from '@/components/RatingText.vue'
import { loggedDay } from '@/dates'
import { ENTRY_KINDS, partLabel } from '@/labels'

const props = withDefaults(
  defineProps<{ entries: Entry[]; showWork?: boolean; byDay?: boolean; deletable?: boolean }>(),
  { showWork: true, byDay: false, deletable: false },
)
const emit = defineEmits<{ delete: [entry: Entry] }>()

/** Neighbouring entries of one day. The API's order decides which are neighbours. */
const groups = computed(() => {
  const found: { key: string; label: string; entries: Entry[] }[] = []
  for (const entry of props.entries) {
    const day = props.byDay ? loggedDay(entry.logged_at, entry.logged_precision) : { key: '', label: '' }
    const last = found.at(-1)
    if (last && last.key === day.key) last.entries.push(entry)
    else found.push({ ...day, entries: [entry] })
  }
  return found
})

/** Everything known about where an entry came from and which part of the work it is about. */
function details(entry: Entry): string {
  return [
    props.showWork ? ENTRY_KINDS[entry.kind] : '',
    providerName(entry.provider_id),
    partLabel(entry.subject_ref),
    entry.progress?.value === undefined ? '' : `${entry.progress.value} ${entry.progress.unit ?? ''}`.trim(),
    entry.deleted_at ? 'removed upstream' : '',
  ].filter(Boolean).join(' · ')
}
</script>

<template>
  <div :class="['days', { 'days--by-day': byDay, 'days--one-work': !showWork }]">
    <section v-for="group in groups" :key="`${group.key}-${group.entries[0]!.id}`">
      <h2 v-if="byDay" class="day">{{ group.label }}</h2>
      <ul class="entries">
        <li v-for="entry in group.entries" :key="entry.id" class="entry">
          <CoverArt
            v-if="showWork"
            class="entry__cover"
            :title="entry.work?.title ?? ''"
            :type="entry.work?.media_type ?? 'other'"
            :image="entry.work?.image"
            small
          />
          <div class="entry__body">
            <p class="entry__title">
              <template v-if="showWork">
                <RouterLink :to="{ name: 'work', params: { id: entry.work_id } }">{{ entry.work?.title ?? 'Untitled work' }}</RouterLink>
                <span v-if="entry.work?.release_year" class="entry__year">{{ ` ${entry.work.release_year}` }}</span>
              </template>
              <template v-else>{{ ENTRY_KINDS[entry.kind] }}</template>
            </p>
            <p v-if="showWork && entry.work?.creators?.length" class="entry__by">
              <CreatorNames :creators="entry.work.creators" />
            </p>
          </div>
          <p v-if="entry.rating || entry.is_liked || entry.has_review" class="entry__opinion">
            <RatingText v-if="entry.rating" :rating="entry.rating" />
            <span v-if="entry.is_liked" class="entry__liked" title="Liked"><AppIcon name="heart" filled /><span class="visually-hidden">Liked</span></span>
            <span v-if="entry.has_review" title="Reviewed"><AppIcon name="review" /><span class="visually-hidden">Reviewed</span></span>
          </p>
          <p class="entry__details">{{ details(entry) }}</p>
          <p class="entry__when"><LoggedAt :at="entry.logged_at" :precision="entry.logged_precision" :time-only="byDay" /></p>
          <button
            v-if="deletable && !entry.deleted_at"
            type="button"
            class="entry__delete"
            :aria-label="`Delete the “${ENTRY_KINDS[entry.kind]}” entry from ${providerName(entry.provider_id)} on ${entry.logged_at.slice(0, 10)}`"
            title="Delete"
            @click="emit('delete', entry)"
          >
            <AppIcon name="remove" />
          </button>
        </li>
      </ul>
    </section>
  </div>
</template>

<style scoped>
.days {
  /* Room for a full date and time, or under a day heading for the time alone. */
  --when: 13.5rem;

  display: grid;
  gap: var(--space-6);
  container-type: inline-size;
}

.days--by-day {
  --when: 4.75rem;
}

.day {
  margin: 0;
  padding-bottom: var(--space-2);
  border-bottom: 1px solid var(--border);
  font-size: var(--size-md);
}

.entries {
  margin: 0;
  padding: 0;
  list-style: none;
}

/* A row's columns are fixed apart from the title, so ratings, sources, and times line up down the
   page. */
.entry {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr) 7rem 13rem var(--when);
  align-items: center;
  column-gap: var(--space-4);
  padding: var(--space-2) 0;
}

/* A sixth column, only where it is used: an empty one would still take up its gap. */
.entry:has(> .entry__delete) {
  grid-template-columns: auto minmax(0, 1fr) 7rem 13rem var(--when) auto;
}

.entry + .entry {
  border-top: 1px solid var(--border);
}

.entry p {
  margin: 0;
}

.entry__cover {
  grid-column: 1;
}

.entry__body {
  grid-column: 2;
  min-width: 0;
}

/* About one work there are no covers, and the text takes their place. */
.days--one-work .entry__body {
  grid-column: 1 / 3;
}

.entry__title {
  font-weight: 600;
  overflow-wrap: anywhere;
}

.entry__year {
  color: var(--text-muted);
  font-weight: 400;
}

.entry__by,
.entry__details,
.entry__when {
  color: var(--text-muted);
  font-size: var(--size-sm);
}

.entry__opinion {
  display: flex;
  grid-column: 3;
  align-items: center;
  gap: var(--space-2);
  color: var(--text);
  font-size: var(--size-sm);
}

.entry__opinion > :not(.rating) {
  display: flex;
  color: var(--text-muted);
}

.entry__opinion > .entry__liked:not(.rating) {
  color: var(--liked);
}

.entry__details {
  grid-column: 4;
}

.entry__when {
  grid-column: 5;
  font-variant-numeric: tabular-nums;
  text-align: right;
}

.entry__delete {
  display: grid;
  grid-column: 6;
  padding: var(--space-2);
  background: none;
  color: var(--text-muted);
}

.entry__delete:hover:not(:disabled) {
  color: var(--danger);
}

@container (max-width: 46rem) {
  .entry,
  .entry:has(> .entry__delete) {
    grid-template-columns: auto minmax(0, 1fr) auto auto;
    column-gap: var(--space-3);
  }

  .entry__cover {
    grid-row: 1 / span 2;
  }

  .entry__opinion {
    grid-row: 1;
  }

  .entry__details {
    grid-row: 2;
    grid-column: 2;
  }

  .days--one-work .entry__details {
    grid-column: 1 / 3;
  }

  .entry__when {
    grid-row: 2;
    grid-column: 3;
  }

  .entry__delete {
    grid-row: 1 / span 2;
    grid-column: 4;
  }
}
</style>
