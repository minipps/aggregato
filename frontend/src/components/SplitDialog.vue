<script setup lang="ts">
import { computed, ref } from 'vue'
import { providerName } from '@/api/providerNames'
import type { Credit } from '@/api/types'
import { CONFIDENCES, sentence } from '@/labels'

const props = withDefaults(defineProps<{ credits: Credit[]; pending?: boolean }>(), { pending: false })
const emit = defineEmits<{ split: [creditIds: number[], newName?: string]; cancel: [] }>()
const selected = ref<number[]>([])
const name = ref('')
const count = computed(() => selected.value.length)

function submit(): void {
  if (count.value && !props.pending) emit('split', selected.value, name.value.trim() || undefined)
}
</script>

<template>
  <form class="dialog" @submit.prevent="submit">
    <h2>Split creator</h2>
    <p class="muted">
      Choose only the credits belonging to the new person. Identity confidence is shown for each.
    </p>
    <fieldset :disabled="props.pending">
      <legend>Credits to move</legend>
      <label v-for="credit in props.credits" :key="credit.id" class="choice">
        <input v-model="selected" type="checkbox" :value="credit.id" />
        {{ credit.creator_name ?? providerName(credit.source) }} · {{ sentence(credit.role) }} · linked {{ CONFIDENCES[credit.link_confidence] }}
      </label>
    </fieldset>
    <label>New name (optional) <input v-model="name" :disabled="props.pending" /></label>
    <p>
      <button type="submit" :disabled="!count || props.pending">
        {{ props.pending ? 'Splitting…' : `Split ${count} credit${count === 1 ? '' : 's'}` }}
      </button>
      <button type="button" :disabled="props.pending" @click="emit('cancel')">Cancel</button>
    </p>
  </form>
</template>
