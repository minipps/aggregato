<script setup lang="ts">
/** Who a work is by, each name a link. */
import type { CreatorRef } from '@/api/types'

defineProps<{ creators: CreatorRef[] }>()
</script>

<template>
  <span class="names">
    <template v-for="(creator, index) in creators" :key="creator.id">{{ index ? ', ' : '' }}<RouterLink :to="{ name: 'creator', params: { id: creator.id } }">{{ creator.name }}</RouterLink></template>
  </span>
</template>

<style scoped>
.names a {
  color: inherit;
  text-decoration: none;
}

.names a:hover {
  color: var(--accent);
  text-decoration: underline;
}
</style>
