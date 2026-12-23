<script setup lang="ts">
/** One work or creator of a match question, with what tells it from another of the same name. */
import { computed } from 'vue'

import type { ResolutionItem } from '@/api/types'
import CoverArt from '@/components/CoverArt.vue'
import { MEDIA_FAMILIES, MEDIA_TYPES, listed } from '@/labels'

const props = defineProps<{ side: ResolutionItem['proposed'] }>()

const name = computed(() => props.side.label ?? props.side.title ?? props.side.name ?? 'Unnamed')
const details = computed(() => {
  const { media_type: type, release_year: year, creators, families } = props.side
  return [
    type && MEDIA_TYPES[type].one,
    year,
    creators?.map((creator) => creator.name).join(', '),
    ...(families ?? []).map((family) => MEDIA_FAMILIES[family]),
  ].filter(Boolean).join(' · ')
})
</script>

<template>
  <div class="side">
    <CoverArt v-if="side.media_type" :title="name" :type="side.media_type" :image="side.image" small />
    <div>
      <strong>{{ name }}</strong>
      <span class="muted">{{ details }}</span>
      <span v-if="side.works?.length" class="muted">Known from {{ listed(side.works) }}</span>
    </div>
  </div>
</template>

<style scoped>
.side {
  display: flex;
  align-items: center;
  gap: var(--space-3);
  min-width: 0;
}

.side .cover {
  flex: none;
}

.side > div {
  display: grid;
  min-width: 0;
  overflow-wrap: anywhere;
}
</style>
