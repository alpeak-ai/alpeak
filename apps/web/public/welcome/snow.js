// Winter: from 1 December to 6 January a little snow settles on the A of the logo, then the page
// goes back to normal on its own. A few flakes drift onto the mark and the snow builds up once
// when the page opens; with reduced motion the snow is simply there. Drawn here in code, no
// picture files. A file, not an inline script, so the pages run under script-src 'self'.
// ?season=winter or ?season=off forces it, for previews. Same drawing as the app (src/lib/season.ts).
(function () {
  var forced = (location.search.match(/[?&]season=(winter|off)\b/) || [])[1];
  var now = new Date();
  var m = now.getMonth(), d = now.getDate();
  var winter = forced ? forced === 'winter' : (m === 11 || (m === 0 && d <= 6));
  if (!winter) return;

  var ICE = '#d3e5ec'; // the A below the snow line: a cold, pale blue
  var LEGS = 'M22 72 L50 28 L78 72';
  var BAR = 'M35.5 55 L64.5 55';
  // Everything above this wavy line on the A's legs is snow (two drips on each leg).
  var SNOW_LINE = 'M0 0H100V39.5C70 39.5 66 40 64.2 41.6C62.6 43 61.4 45.2 60 44.6C58.6 44 58.4 41.8 57 41.2C55.6 40.6 54 41.4 50 41.4C46 41.4 45 41 43.8 41.8C42.6 42.6 42.2 45.8 40.6 45.6C39 45.4 38.6 42.8 37.2 41.6C36 40.6 32 39.5 0 39.5Z';
  // The upper half of the crossbar is snow, with a soft mound on top.
  var BAR_TOP = 'M30 44H70V55.2C66 55.6 63 54.8 60 55.2C57 55.6 56 54.8 54 55.2C52 55.6 50.4 54.8 48.4 55.2C46.4 55.6 44.6 54.8 42.6 55.2C38 55.6 34 54.8 30 55.2Z';
  var MOUND = 'M41.2 52C41.8 50.2 43.4 49.6 45.2 49.9C47 50.2 48.2 49 50.2 49.1C52.2 49.2 53.2 50.2 55 49.9C56.8 49.6 58.2 50.2 58.8 52Z';

  function legs(c) { return '<path d="' + LEGS + '" fill="none" stroke="' + c + '" stroke-width="9" stroke-linejoin="round" stroke-linecap="round"/>'; }
  function bar(c) { return '<path d="' + BAR + '" stroke="' + c + '" stroke-width="6.5" stroke-linecap="round"/>'; }

  function snow(mark) {
    var svg = mark.querySelector('svg');
    if (!svg || svg.querySelector('.snow')) return;
    var tile = svg.querySelector('rect');
    svg.innerHTML = (tile ? tile.outerHTML : '') +
      '<g class="snow">' +
      '<clipPath id="alpeak-snow-bar"><path class="snow-bar" d="' + BAR_TOP + '"/></clipPath>' +
      '<clipPath id="alpeak-snow-peak"><path class="snow-peak" d="' + SNOW_LINE + '"/></clipPath>' +
      bar(ICE) + '<g clip-path="url(#alpeak-snow-bar)">' + bar('#fff') + '</g>' +
      '<path class="snow-mound" d="' + MOUND + '" fill="#fff"/>' +
      legs(ICE) + '<g clip-path="url(#alpeak-snow-peak)">' + legs('#fff') + '</g></g>';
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
