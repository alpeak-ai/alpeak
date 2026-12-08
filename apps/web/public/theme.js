// Light or dark before the first paint (a plain script in <head>, so no flash): the choice
// saved on this device in Settings (Appearance), else the device's own setting. Kept tiny
// and dependency-free; src/theme.ts saves the choice and calls window.alpeakTheme().
;(function () {
  var media = window.matchMedia ? window.matchMedia('(prefers-color-scheme: dark)') : null
  function apply() {
    var saved = null
    try { saved = localStorage.getItem('alpeak.theme') } catch (e) { /* storage blocked */ }
    var dark = saved === 'dark' || (saved !== 'light' && !!media && media.matches)
    var root = document.documentElement
    root.setAttribute('data-theme', dark ? 'dark' : 'light')
    var metas = document.querySelectorAll('meta[name="theme-color"]')
    for (var i = 0; i < metas.length; i++) metas[i].setAttribute('content', dark ? '#0f161b' : '#f4f7f9')
    return dark
  }
  window.alpeakTheme = apply
  apply()
  if (media) {
    if (media.addEventListener) media.addEventListener('change', apply)
    else if (media.addListener) media.addListener(apply)
  }
})()
