// A line for the time of year under the hero title: the one whose data-months holds the
// current month (1-12) is shown, the others stay hidden. Without script, none shows.
(function () {
  var month = String(new Date().getMonth() + 1);
  document.querySelectorAll('.season[data-months]').forEach(function (el) {
    if (el.getAttribute('data-months').split(' ').indexOf(month) !== -1) el.hidden = false;
  });
})();
