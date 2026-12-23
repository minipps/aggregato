<script setup lang="ts">
/** How long ago something happened, or how soon it will. The exact time is one hover away. */
import { computed, onUnmounted, ref } from 'vue'

import { fromNow } from '@/dates'

const REFRESH_MS = 30_000

const props = defineProps<{ at: string }>()

const now = ref(new Date())
const timer = setInterval(() => { now.value = new Date() }, REFRESH_MS)
onUnmounted(() => clearInterval(timer))

const exact = computed(() =>
  new Intl.DateTimeFormat(undefined, { dateStyle: 'long', timeStyle: 'short' }).format(new Date(props.at)),
)
</script>

<template><time :datetime="at" :title="exact">{{ fromNow(at, now) }}</time></template>
