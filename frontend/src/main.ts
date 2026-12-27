import { createApp } from 'vue'

import App from './App.vue'
import { router } from './router'
import { reloadWhenOutdated } from './router/outdated'
import { watchReturns } from './router/returning'
// Self-hosted and bundled by Vite: the UI never fetches a font from a third party. Of the text font
// only the weight axis is loaded, and of the one for headings only its bold Latin letters: with all
// of its Japanese ones it is over a hundred files.
import '@fontsource-variable/instrument-sans/wght.css'
import '@fontsource/zen-maru-gothic/latin-700.css'
import './styles/main.css'

reloadWhenOutdated(router)
watchReturns(router)
createApp(App).use(router).mount('#app')
