<script setup lang="ts">
/** Works as covers, with who they are by, when they came out, and how they were rated. */
import type { CreatorRef, Work } from '@/api/types'
import CoverArt from '@/components/CoverArt.vue'
import CreatorNames from '@/components/CreatorNames.vue'
import RatingText from '@/components/RatingText.vue'

const props = defineProps<{
  works: Work[]
  /** The creator whose page this is on, who needs no naming there. */
  besides?: string
}>()

function makers(work: Work): CreatorRef[] {
  return (work.creators ?? []).filter(({ id }) => id !== props.besides)
}
</script>

<template>
  <ul class="grid">
    <li v-for="work in works" :key="work.id" class="work">
      <CoverArt class="work__cover" :title="work.title" :type="work.media_type" :image="work.image" />
      <div class="work__text">
        <p class="work__title">
          <!-- The link covers the whole tile, so the artwork is a target without a second link. -->
          <RouterLink :to="{ name: 'work', params: { id: work.id } }">{{ work.title }}</RouterLink>
        </p>
        <p v-if="makers(work).length" class="work__by"><CreatorNames :creators="makers(work)" /></p>
        <p v-if="work.release_year || work.rating" class="work__meta">
          <span v-if="work.release_year">{{ work.release_year }}</span>
          <RatingText v-if="work.rating" :rating="work.rating" />
        </p>
      </div>
    </li>
  </ul>
</template>

<style scoped>
.grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(9.5rem, 1fr));
  column-gap: var(--gap);
  margin: 0;
  padding: 0;
  list-style: none;
}

/* Covers and texts share their row's two lines, so square and upright covers stand on one line and
   their titles start together however long they are. */
.work {
  position: relative;
  display: grid;
  grid-row: span 2;
  grid-template-rows: subgrid;
  row-gap: var(--space-2);
  min-width: 0;
}

.work__cover {
  align-self: end;
  transition: box-shadow var(--fast) ease-out;
}

.work:hover .work__cover {
  box-shadow: 0 0 0 2px var(--accent);
}

.work__text {
  padding-bottom: var(--space-6);
}

.work p {
  margin: 0;
}

.work__title {
  font-weight: 600;
  line-height: 1.3;
  overflow-wrap: anywhere;
}

.work__title a {
  display: -webkit-box;
  overflow: hidden;
  color: var(--text);
  text-decoration: none;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 2;
}

.work__title a::after {
  content: '';
  position: absolute;
  inset: 0;
  border-radius: var(--radius);
}

.work__title a:focus-visible {
  outline: none;
}

.work__title a:focus-visible::after {
  outline: 2px solid var(--focus);
  outline-offset: 4px;
}

.work__by {
  position: relative;
  z-index: 1;
  width: fit-content;
  color: var(--text-muted);
  font-size: var(--size-sm);
}

.work__meta {
  display: flex;
  flex-wrap: wrap;
  gap: 0 var(--space-3);
  color: var(--text-muted);
  font-size: var(--size-sm);
  font-variant-numeric: tabular-nums;
}

.work__meta .rating {
  color: var(--text);
}

@media (max-width: 40rem) {
  .grid {
    grid-template-columns: repeat(auto-fill, minmax(6.5rem, 1fr));
    column-gap: var(--space-3);
  }

  .work__title,
  .work__by,
  .work__meta {
    font-size: var(--size-sm);
  }
}
</style>
