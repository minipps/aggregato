<script setup lang="ts">
/** A rating as the platform gave it, out of the top of its own scale. */
import type { Rating } from '@/api/types'
import AppIcon from '@/components/AppIcon.vue'

defineProps<{ rating: Rating }>()
</script>

<template>
  <span class="rating">
    <AppIcon name="star" filled />
    <span class="visually-hidden">Rated</span>
    <span>{{ rating.raw }}<template v-if="rating.scale_max"><span class="rating__max" aria-hidden="true">/{{ rating.scale_max }}</span><span class="visually-hidden"> out of {{ rating.scale_max }}</span></template></span>
  </span>
</template>

<style scoped>
.rating {
  display: inline-flex;
  align-items: baseline;
  gap: 0.3em;
  font-weight: 600;
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}

.rating .icon {
  width: 0.95em;
  height: 0.95em;
  align-self: center;
  color: var(--rating);
}

.rating__max {
  color: var(--text-muted);
  font-weight: 400;
}
</style>
