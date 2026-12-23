<script setup lang="ts">
/**
 * Sign in: the API token is exchanged for a session cookie, once, and then forgotten.
 *
 * The token is sent in an Authorization header. After the exchange, the server's HttpOnly session
 * cookie is used for API requests.
 */

import { ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { login, toProblem } from '@/api/client'
import { loadSession } from '@/api/session'
import type { Problem } from '@/api/types'
import ErrorState from '@/components/ErrorState.vue'

const route = useRoute()
const router = useRouter()

const token = ref('')
const submitting = ref(false)
const problem = ref<Problem | undefined>(undefined)

async function submit(): Promise<void> {
  submitting.value = true
  problem.value = undefined
  try {
    await login(token.value)
    token.value = ''
    // The read-only token signs in here too, so what this session may do is only known now.
    await loadSession()
    const next = route.query['next']
    await router.replace(typeof next === 'string' && next.startsWith('/') ? next : '/')
  } catch (caught) {
    problem.value = toProblem(caught)
  } finally {
    submitting.value = false
  }
}
</script>

<template>
  <form class="card login" @submit.prevent="submit">
    <h1>Sign in</h1>
    <div class="field">
      <label for="api-token">API token</label>
      <!-- The one thing to do on this page. -->
      <input
        id="api-token"
        v-model="token"
        type="password"
        name="token"
        autocomplete="current-password"
        autofocus
        required
        aria-describedby="token-help"
      />
    </div>
    <p id="token-help" class="muted">
      The one Aggregato was set up with, as AGGREGATO_TOKEN or in its configuration file. This browser does not keep it. A
      read-only token works too.
    </p>
    <ErrorState v-if="problem" :problem="problem" />
    <button type="submit" :disabled="submitting || token === ''">{{ submitting ? 'Signing in…' : 'Sign in' }}</button>
  </form>
</template>

<style scoped>
.login {
  width: min(100%, 26rem);
  margin: 10vh auto 0;
}

.login h1 {
  margin: 0;
}
</style>
