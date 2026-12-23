// Before the first paint, so that a page never flashes in the other theme. The rest is in src/theme.ts.
try {
  const theme = localStorage.getItem('theme')
  if (theme) document.documentElement.dataset.theme = theme
} catch {
  // Without storage the device decides.
}
