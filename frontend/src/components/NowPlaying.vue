<script setup lang="ts">
/** What the providers report as playing right now. Nothing at all while nothing plays. */
import { computed } from 'vue'

import { useLiveSocket } from '@/api/liveSocket'
import { providerName } from '@/api/providerNames'
import type { NowPlayingItem, NowPlayingSnapshot } from '@/api/types'
import CoverArt from '@/components/CoverArt.vue'

const live = useLiveSocket(
  '/ws/now-playing',
  (value): value is NowPlayingSnapshot =>
    typeof value === 'object' && value !== null && 'items' in value && Array.isArray(value.items),
)
// Without a connection nobody would say that the music stopped.
const items = computed(() => (live.connected.value ? (live.message.value?.items ?? []) : []))

/** A credit can appear once for each role. */
function names(item: NowPlayingItem): string {
  return [...new Set(item.credits.map((credit) => credit.credited_as ?? credit.creator_name))].join(', ')
}
</script>

<template>
  <section v-if="items.length" class="card playing" aria-labelledby="playing-heading">
    <h2 id="playing-heading">Now playing</h2>
    <ul>
      <li v-for="item in items" :key="item.provider_id">
        <CoverArt class="playing__cover" :title="item.work.title" :type="item.work.media_type" :image="item.work.image" />
        <div>
          <!-- It has no page of its own until it is logged, so the title searches for it. -->
          <p class="playing__title">
            <RouterLink :to="{ name: 'library', query: { q: item.work.title } }">{{ item.work.title }}</RouterLink>
          </p>
          <p v-if="item.credits.length">{{ names(item) }}</p>
          <p class="muted">{{ providerName(item.provider_id) }}</p>
        </div>
      </li>
    </ul>
  </section>
</template>

<style scoped>
.playing ul {
  display: grid;
  gap: var(--space-4);
  margin: 0;
  padding: 0;
  list-style: none;
}

.playing li {
  display: grid;
  grid-template-columns: 7rem minmax(0, 1fr);
  gap: var(--space-4);
  align-items: center;
}

.playing__title {
  font-family: var(--font-round);
  font-size: var(--size-xl);
  font-weight: 700;
  line-height: 1.25;
  overflow-wrap: anywhere;
}

.playing__title a {
  color: var(--text);
  text-decoration: none;
}

.playing__title a:hover {
  color: var(--accent);
}
</style>
