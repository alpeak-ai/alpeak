// Winter: from 1 December to 6 January a little snow settles on the logo, then the page goes back
// to normal on its own. A few flakes drift onto the mark once when the page opens; with reduced
// motion the snow is simply there. Drawn here in code, no picture files. A file, not an inline
// script, so the pages run under script-src 'self'. ?season=winter or ?season=off forces it, for previews.
(function () {
  var forced = (location.search.match(/[?&]season=(winter|off)\b/) || [])[1];
  var now = new Date();
  var m = now.getMonth(), d = now.getDate();
  var winter = forced ? forced === 'winter' : (m === 11 || (m === 0 && d <= 6));
  if (!winter) return;

  var NS = 'http://www.w3.org/2000/svg';
  // Snow resting on the top of the tile: deeper over the middle, thin at the corners.
  var DRIFT = 'M0 0H100V8.4C96 10 92 11.6 87 11.1C82 10.5 79 8.9 73 9.5C67 10 63 13.5 57 13.8C51 14 47 11.9 41 11.9C35 11.9 31 13.8 25 13.2C19 12.7 15 9.7 10 9.7C6 9.7 3 10.5 0 10.3Z';

  function snow(mark) {
    var svg = mark.querySelector('svg');
    if (!svg || svg.querySelector('.snow')) return;
    var g = document.createElementNS(NS, 'g');
    g.setAttribute('class', 'snow');
    g.innerHTML =
      '<clipPath id="alpeak-snow-tile"><rect width="100" height="100" rx="22"/></clipPath>' +
      '<g clip-path="url(#alpeak-snow-tile)"><g class="snow-drift">' +
      '<path d="' + DRIFT + '" fill="#c6dbe4" transform="translate(0 1.8)"/>' +
      '<path d="' + DRIFT + '" fill="#fff"/></g></g>';
    svg.appendChild(g);
    var flakes = document.createElement('span');
    flakes.className = 'flakes';
    for (var i = 0; i < 5; i++) flakes.appendChild(document.createElement('i'));
    mark.appendChild(flakes);
  }

  function run() {
    document.documentElement.classList.add('winter');
    Array.prototype.forEach.call(document.querySelectorAll('.logo-mark'), snow);
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', run);
  else run();
})();
