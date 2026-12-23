<script setup lang="ts">
/**
 * A work's artwork, square for music and upright for the rest.
 *
 * Without artwork the space is filled in the colour of the media type. That is also what an image
 * the server could not fetch turns into: the API answers with a single transparent pixel then.
 *
 * Decorative: the title is always beside it.
 */
import { computed, ref, watch } from 'vue'

import { thumbnail } from '@/api/images'
import type { MediaType } from '@/api/types'
import AppIcon from '@/components/AppIcon.vue'

const props = defineProps<{
  title: string
  type: MediaType
  image?: string | null | undefined
  /** In a list row: no room for the title on missing artwork. */
  small?: boolean
}>()

const missing = ref(false)
const square = computed(() => props.type === 'album' || props.type === 'track')

watch(() => props.image, () => { missing.value = false })

function check(event: Event): void {
  missing.value = (event.target as HTMLImageElement).naturalWidth <= 1
}
</script>

<template>
  <span
    :class="['cover', { 'cover--square': square, 'cover--small': small }]"
    :style="{ '--type': `var(--type-${type})` }"
    aria-hidden="true"
  >
    <img
      v-if="image && !missing"
      :src="thumbnail(image)"
      alt=""
      width="400"
      :height="square ? 400 : 600"
      loading="lazy"
      decoding="async"
      @load="check"
      @error="missing = true"
    />
    <span v-else class="cover__blank">
      <AppIcon :name="type" />
      <span v-if="!small" class="cover__title">{{ title }}</span>
    </span>
  </span>
</template>

<style scoped>
.cover {
  position: relative;
  display: block;
  width: 100%;
  aspect-ratio: 2 / 3;
  overflow: hidden;
  border-radius: var(--radius);
  background: var(--surface-raised);
}

.cover--square {
  aspect-ratio: 1;
}

.cover--small {
  width: 2.75rem;
  border-radius: var(--radius-sm);
}

/* A hairline over the edge keeps a dark cover from melting into the page. */
.cover::after {
  content: '';
  position: absolute;
  inset: 0;
  border: 1px solid color-mix(in srgb, var(--text) 12%, transparent);
  border-radius: inherit;
}

.cover img {
  display: block;
  width: 100%;
  height: 100%;
  object-fit: cover;
}

.cover__blank {
  display: flex;
  flex-direction: column;
  justify-content: space-between;
  height: 100%;
  padding: 10%;
  background:
    linear-gradient(160deg, color-mix(in srgb, var(--type) 26%, transparent), transparent 70%),
    var(--surface);
  color: var(--type);
}

.cover--small .cover__blank {
  align-items: center;
  justify-content: center;
}

.cover__title {
  display: -webkit-box;
  overflow: hidden;
  color: var(--text);
  font-size: var(--size-sm);
  font-weight: 600;
  line-height: 1.25;
  overflow-wrap: anywhere;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 4;
}
</style>
