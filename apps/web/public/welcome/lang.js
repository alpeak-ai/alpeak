// Language of the public pages. The French pages live in fr/ and each page names its twin
// in a <link rel="alternate" hreflang>. A visitor whose browser asks for French first lands
// on the French page; picking a language with the EN/FR switch is remembered on this device
// and wins from then on. A file, not an inline script, so the pages run under
// script-src 'self'. It sits in <head> so the switch happens before anything is drawn.
(function () {
  var KEY = 'alpeak.lang';
  var here = (document.documentElement.lang || 'en').slice(0, 2);
  var chosen = null;
  try { chosen = localStorage.getItem(KEY); } catch (e) { /* storage off: browser language only */ }

  document.addEventListener('click', function (e) {
    var a = e.target.closest && e.target.closest('a[data-lang]');
    if (!a) return;
    try { localStorage.setItem(KEY, a.getAttribute('data-lang')); } catch (err) { /* nothing to remember */ }
  });

  var first = ((navigator.languages && navigator.languages[0]) || navigator.language || '').toLowerCase();
  // Without a choice, only English pages move (to French); a French link someone shared stays French.
  var want = chosen || (here === 'en' && first.indexOf('fr') === 0 ? 'fr' : here);
  if (want === here) return;
  var twin = document.querySelector('link[rel="alternate"][hreflang="' + want + '"]');
  if (twin) location.replace(twin.href + location.search + location.hash);
})();
