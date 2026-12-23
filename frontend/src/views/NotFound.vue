<script setup lang="ts">
import EmptyState from '@/components/EmptyState.vue'
</script>

<template>
  <section>
    <h1>Page not found</h1>
    <EmptyState title="There is nothing at this address" detail="The link may be old or mistyped.">
      <p><RouterLink :to="{ name: 'dashboard' }">Go to the home page</RouterLink></p>
    </EmptyState>
  </section>
</template>
