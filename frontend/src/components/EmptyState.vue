<script setup lang="ts">
/** Shared empty state. Nothing found is a normal outcome, not a failure — so it is not an alert. */
import SleepingCat from './SleepingCat.vue'

const props = defineProps<{ title: string; detail?: string }>()
</script>

<template>
  <div class="state">
    <SleepingCat />
    <p class="state__title">{{ props.title }}</p>
    <p v-if="props.detail" class="state__detail">{{ props.detail }}</p>
    <slot />
  </div>
</template>

<style scoped>
.state {
  display: grid;
  justify-items: center;
  gap: var(--space-1);
  padding: var(--space-8) var(--space-4);
  text-align: center;
}

.state__title {
  margin: var(--space-3) 0 0;
  font-family: var(--font-round);
  font-size: var(--size-lg);
  font-weight: 700;
}

.state__detail {
  margin: 0;
  color: var(--text-muted);
}
</style>
