import { createRouter, createWebHistory, type RouteRecordRaw } from 'vue-router'

import { showTitle } from './title'

declare module 'vue-router' {
  interface RouteMeta {
    /** The page's name in the browser tab. A page about one item replaces it with the item's. */
    title?: string
    /** The navigation entry a page belongs to when it has none of its own. */
    section?: string
  }
}

// Views are code-split: an operator lands on one screen, and pulling the whole app down to render
// it is the wrong trade on a single-board host.
export const routes: RouteRecordRaw[] = [
  { path: '/', name: 'dashboard', component: () => import('@/views/Dashboard.vue') },
  { path: '/login', name: 'login', meta: { title: 'Sign in' }, component: () => import('@/views/Login.vue') },
  { path: '/log', name: 'log', meta: { title: 'Log' }, component: () => import('@/views/Log.vue') },
  { path: '/library', name: 'library', meta: { title: 'Library' }, component: () => import('@/views/Library.vue') },
  // Its address before it was called the library.
  { path: '/media', redirect: { name: 'library' } },
  { path: '/works/:id', name: 'work', meta: { title: 'Work', section: 'library' }, component: () => import('@/views/Work.vue') },
  { path: '/creators', name: 'creators', meta: { title: 'Creators' }, component: () => import('@/views/Creators.vue') },
  { path: '/creators/:id', name: 'creator', meta: { title: 'Creator', section: 'creators' }, component: () => import('@/views/Creator.vue') },
  { path: '/stats', name: 'stats', meta: { title: 'Stats' }, component: () => import('@/views/Stats.vue') },
  { path: '/providers', name: 'providers', meta: { title: 'Providers' }, component: () => import('@/views/Providers.vue') },
  { path: '/sync-history', name: 'sync-history', meta: { title: 'Sync history' }, component: () => import('@/views/SyncHistory.vue') },
  { path: '/ingest-failures', name: 'ingest-failures', meta: { title: 'Failed records' }, component: () => import('@/views/IngestFailures.vue') },
  { path: '/resolution', name: 'resolution', meta: { title: 'Matches to review' }, component: () => import('@/views/Resolution.vue') },
  { path: '/settings', name: 'settings', meta: { title: 'Settings' }, component: () => import('@/views/Settings.vue') },
  { path: '/:unknown(.*)*', name: 'not-found', meta: { title: 'Page not found' }, component: () => import('@/views/NotFound.vue') },
]

export const router = createRouter({
  history: createWebHistory(),
  routes,
  scrollBehavior(to, from, savedPosition) {
    if (savedPosition) return savedPosition
    // A filter kept in the address changes the query only, and must not move the page.
    return to.path === from.path ? false : { top: 0 }
  },
})

router.afterEach((to, from, failure) => {
  if (!failure && (to.path !== from.path || from.matched.length === 0)) showTitle(to.meta.title)
})
