<script setup lang="ts">
/** One choice for a media type or for a whole family of them. */
import { MEDIA_FAMILIES, MEDIA_TYPES, TYPES_BY_FAMILY } from '@/labels'

const type = defineModel<string>({ required: true })
</script>

<template>
  <div class="field">
    <label for="filter-type">Type</label>
    <select id="filter-type" v-model="type">
      <option value="">Everything</option>
      <template v-for="(types, family) in TYPES_BY_FAMILY" :key="family">
        <hr />
        <option v-if="types.length > 1" :value="family">{{ MEDIA_FAMILIES[family] }}</option>
        <option v-for="one in types" :key="one" :value="one">{{ MEDIA_TYPES[one].many }}</option>
      </template>
    </select>
  </div>
</template>
