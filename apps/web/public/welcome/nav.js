// Keeps the address bar's #anchor in step with the section on screen, so a copied link opens
// where the reader was, and marks that section in the top menu. A file, not an inline script,
// so the page runs under script-src 'self'. replaceState adds no history entries, and nothing
// changes until the reader scrolls, so a link that opens on #pricing keeps saying #pricing.
(function () {
  if (!history.replaceState) return;
  var sections = Array.prototype.slice.call(document.querySelectorAll('main section[id]'));
  var links = document.querySelectorAll('.nav nav a');
  var current = location.hash.slice(1);
  var queued = false;
  function set(id) {
    if (id === current) return;
    current = id;
    history.replaceState(history.state, '', location.pathname + location.search + (id ? '#' + id : ''));
    links.forEach(function (a) {
      if (a.getAttribute('href') === '#' + id) a.setAttribute('aria-current', 'true');
      else a.removeAttribute('aria-current');
    });
  }
  // The section on screen is the last one whose top has passed a third of the window.
  function check() {
    queued = false;
    var line = window.innerHeight / 3;
    var id = '';
    sections.forEach(function (s) { if (s.getBoundingClientRect().top <= line) id = s.id; });
    set(id);
  }
  window.addEventListener('scroll', function () {
    if (!queued) { queued = true; requestAnimationFrame(check); }
  }, { passive: true });
})();
