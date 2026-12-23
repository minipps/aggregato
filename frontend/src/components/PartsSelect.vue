<script setup lang="ts">
/** Whether to look at whole works only, or at their episodes, chapters, and tracks as well. */
const parts = defineModel<string>({ required: true })
</script>

<template>
  <div class="field">
    <label for="filter-parts">Detail</label>
    <select id="filter-parts" v-model="parts">
      <option value="">Whole works</option>
      <option value="all">With episodes</option>
    </select>
  </div>
</template>
