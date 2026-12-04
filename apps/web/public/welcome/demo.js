// The "Life happens" demo on the landing page: one plan week, one life event, and the coach
// reworking the week around it. A file, not an inline script, so the page runs under
// script-src 'self' (nginx, site/build.mjs). Without scripts the page shows the work-trip
// story as plain HTML; this replays it for what the visitor picks. Two stories: a work trip
// (default) and bouldering with friends; a shared link can pick one with ?story=bouldering.
(function () {
  var root = document.getElementById('demo');
  if (!root) return;
  var log = root.querySelector('.demo-log');
  var weekEl = root.querySelector('.demo-week');
  var lbl = root.querySelector('.demo-ask .lbl');
  var optsEl = root.querySelector('.demo-ask .days');
  var tabs = root.querySelectorAll('.stories button');
  var DAYS = ['mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun'];
  // The words and stories, in English. A translated page sets window.ALPEAK_TEXT.demo to the
  // same shape first (fr/text.js), so the replay below never holds any text of its own.
  var T = (window.ALPEAK_TEXT && window.ALPEAK_TEXT.demo) || english();
  var NAMES = T.names, SHORT = T.short, BASE = T.base, SCENARIOS = T.scenarios, UI = T.ui;

  function english() {
    var NAMES = { mon: 'Monday', tue: 'Tuesday', wed: 'Wednesday', thu: 'Thursday', fri: 'Friday', sat: 'Saturday', sun: 'Sunday' };
    var SHORT = { mon: 'Mon', tue: 'Tue', wed: 'Wed', thu: 'Thu', fri: 'Fri', sat: 'Sat', sun: 'Sun' };
    var REST = { t: 'Rest', rest: true };
    var BASE = {
      mon: { t: 'Lower body', m: '45 min', done: true }, tue: REST,
      wed: { t: 'Upper body', m: '45 min · includes heavy rows' }, thu: REST,
      fri: { t: 'Lower body', m: '45 min' }, sat: REST, sun: REST
    };
    var TRIP = { t: 'Work trip', m: 'Travel day', event: true, quiet: true };
    var CLIMB = { t: 'Bouldering with friends', m: 'Your plan works around it', event: true };
    var LATE = 'Flight was delayed, I got in at 1 am.';
    var TOAST = 'My forearms are toast from yesterday.';
    var CLIMB_AFTER = "Makes sense after a day on the wall. Today's pulling is swapped for presses and core, and the rows come back next week.";

    var SCENARIOS = {
      travel: {
        label: 'Try it: work trip Tuesday to Thursday. The hotel has',
        group: 'What the hotel has',
        first: 'nothing',
        done: 'Done. Safe travels.',
        options: [
          { id: 'nothing', label: 'Nothing', ask: 'Work trip Tuesday to Thursday. The hotel has nothing, just my room.',
            reply: "Got it. Wednesday becomes a 25-minute hotel-room workout: push-ups, backpack rows, split squats and a plank. Same muscles, no equipment.",
            plan: { tue: TRIP, wed: { t: 'Hotel-room workout', m: '25 min · no equipment' }, thu: TRIP },
            after: 'wed', said: LATE,
            afterReply: "Then let's keep it short: 15 minutes, just push-ups, split squats and the plank. Friday stays as planned.",
            afterPlan: { wed: { t: 'Hotel-room workout', m: '15 min · short version' } } },
          { id: 'dumbbells', label: 'Dumbbells', ask: 'Work trip Tuesday to Thursday. The hotel has a few dumbbells.',
            reply: "Perfect. Wednesday's upper body works with dumbbells: presses, one-arm rows and raises, about 40 minutes.",
            plan: { tue: TRIP, wed: { t: 'Upper body', m: '40 min · hotel dumbbells' }, thu: TRIP },
            after: 'wed', said: LATE,
            afterReply: "Then let's keep it short: 20 minutes, presses and rows only. Friday stays as planned.",
            afterPlan: { wed: { t: 'Upper body', m: '20 min · short version' } } },
          { id: 'gym', label: 'Small gym', ask: 'Work trip Tuesday to Thursday. The hotel has a small gym.',
            reply: "Nice, a small gym covers most of it. Wednesday's upper body stays, with machines and dumbbells in place of the barbell.",
            plan: { tue: TRIP, wed: { t: 'Upper body', m: '45 min · hotel gym' }, thu: TRIP },
            after: 'wed', said: LATE,
            afterReply: "Then let's keep it short: 25 minutes, the main exercises only. Friday stays as planned.",
            afterPlan: { wed: { t: 'Upper body', m: '25 min · short version' } } }
        ]
      },
      bouldering: {
        label: "Try it: you're going bouldering with friends on",
        group: 'Pick the day',
        first: 'wed',
        done: 'Done. Have fun on the wall.',
        options: [
          { id: 'tue', label: 'Tue', ask: 'Going bouldering with friends on Tuesday.',
            reply: "Sounds fun. Upper body is the day after, so I'd keep it but leave out the heavy rows. Your grip will need the break.",
            plan: { tue: CLIMB, wed: { t: 'Upper body', m: '45 min · lighter pulls' } },
            after: 'wed', said: TOAST, afterReply: CLIMB_AFTER,
            afterPlan: { wed: { t: 'Upper body', m: '40 min · presses and core' } } },
          { id: 'wed', label: 'Wed', ask: 'Going bouldering with friends on Wednesday.',
            reply: "Sounds fun. Bouldering is a big day for your grip and back, so I'd move your upper body workout to Thursday and leave out the heavy rows.",
            plan: { wed: CLIMB, thu: { t: 'Upper body', m: '45 min · lighter pulls' } },
            after: 'thu', said: TOAST, afterReply: CLIMB_AFTER,
            afterPlan: { thu: { t: 'Upper body', m: '40 min · presses and core' } } },
          { id: 'thu', label: 'Thu', ask: 'Going bouldering with friends on Thursday.',
            reply: "Sounds fun. I'd keep Wednesday's upper body but leave out the heavy rows, so your arms are fresh for the wall.",
            plan: { wed: { t: 'Upper body', m: '40 min · no heavy rows' }, thu: CLIMB },
            after: 'fri', said: TOAST,
            afterReply: 'Good timing, today is legs. I swapped the deadlifts for hip thrusts so your hands get a rest too.',
            afterPlan: { fri: { t: 'Lower body', m: '45 min · easy on the grip' } } },
          { id: 'sat', label: 'Sat', ask: 'Going bouldering with friends on Saturday.',
            reply: "Sounds fun. Nothing else needs to move: Friday's legs won't get in the way, and Sunday stays a rest day to recover.",
            plan: { sat: CLIMB },
            after: 'sun', said: TOAST,
            afterReply: "That's what today is for. Monday is lower body, so your arms get another day off. Nothing to change.",
            afterPlan: {} }
        ]
      }
    };
    return {
      names: NAMES, short: SHORT, base: BASE, scenarios: SCENARIOS,
      ui: {
        monday: 'Monday', morning: '{day} morning', proposed: 'Proposed change',
        waits: 'Nothing moves until you say so.', apply: 'Apply', applied: 'Applied ✓',
        again: 'Play again', workouts: function (n) { return n + ' workouts'; }
      }
    };
  }

  var reduced = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  var run = 0;
  var started = false;
  var current = 'travel';

  function el(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text) e.textContent = text;
    return e;
  }
  function wait(ms, token) {
    return new Promise(function (ok, stop) {
      setTimeout(function () { token === run ? ok() : stop('stale'); }, reduced ? Math.min(ms, 250) : ms);
    });
  }
  function say(text, me) { log.appendChild(el('div', me ? 'bubble me' : 'bubble', text)); }
  function typing(token, ms) {
    var dots = el('div', 'typing');
    dots.setAttribute('aria-hidden', 'true');
    dots.appendChild(el('i')); dots.appendChild(el('i')); dots.appendChild(el('i'));
    log.appendChild(dots);
    return wait(ms, token).then(function () { dots.remove(); }, function (e) { dots.remove(); throw e; });
  }
  // What the day said before: its title, or its details when only those change.
  function before(old, now) { return old.t === now.t ? old.m : old.t; }
  function merge(week, changes) {
    var out = {};
    DAYS.forEach(function (d) { out[d] = changes[d] || week[d]; });
    return out;
  }
  // week: day -> session; marks: day -> 'pending' | 'changed'; was: day -> what it said before.
  function drawWeek(week, marks, was) {
    weekEl.querySelectorAll('.day').forEach(function (n) { n.remove(); });
    var count = 0;
    DAYS.forEach(function (d) {
      var s = week[d];
      if (!s.rest && !s.event) count++;
      var row = el('div', 'day');
      row.appendChild(el('span', 'dn', SHORT[d]));
      var cls = 'sess' + (s.rest ? ' rest' : '') + (s.event ? ' event' : '') + (s.done ? ' done' : '') + (marks[d] ? ' ' + marks[d] : '');
      var box = el('div', cls);
      if (was[d]) box.appendChild(el('s', '', was[d]));
      box.appendChild(el('b', '', s.t));
      if (s.m) box.appendChild(el('small', '', s.m));
      row.appendChild(box);
      weekEl.appendChild(row);
    });
    weekEl.querySelector('.wk-h span').textContent = UI.workouts(count);
  }

  // The option buttons for a scenario ("Nothing / Dumbbells / Small gym" or the days).
  function setScenario(name) {
    current = name;
    var sc = SCENARIOS[name];
    tabs.forEach(function (b) { b.setAttribute('aria-pressed', String(b.dataset.story === name)); });
    lbl.textContent = sc.label;
    optsEl.setAttribute('aria-label', sc.group);
    optsEl.textContent = '';
    sc.options.forEach(function (o) {
      var b = el('button', '', o.label);
      b.type = 'button';
      b.dataset.opt = o.id;
      b.setAttribute('aria-pressed', 'false');
      b.addEventListener('click', function () { play(o.id); });
      optsEl.appendChild(b);
    });
  }

  function play(optId) {
    started = true;
    var token = ++run;
    var sc = SCENARIOS[current];
    var story = sc.options.filter(function (o) { return o.id === optId; })[0];
    optsEl.querySelectorAll('button').forEach(function (b) { b.setAttribute('aria-pressed', String(b.dataset.opt === optId)); });
    var replay = root.querySelector('.demo-replay');
    if (replay) replay.remove();
    log.textContent = '';
    var week = BASE;
    drawWeek(week, {}, {});

    var was = {};
    var marks = {};
    Object.keys(story.plan).forEach(function (d) { was[d] = before(BASE[d], story.plan[d]); marks[d] = 'pending'; });
    var planned = merge(week, story.plan);

    log.appendChild(el('div', 'when', UI.monday));
    return wait(500, token).then(function () {
      say(story.ask, true);
      return typing(token, 1300);
    }).then(function () {
      say(story.reply);
      var card = el('div', 'proposal');
      card.appendChild(el('div', 'change-h', UI.proposed));
      DAYS.forEach(function (d) {
        var now = story.plan[d];
        if (!now) return;
        var r = el('div', 'change-row');
        r.appendChild(el('span', '', SHORT[d]));
        r.appendChild(el('s', '', BASE[d].t));
        r.appendChild(el('b', '', now.event ? now.t : now.t + ', ' + now.m.split(' · ')[1]));
        card.appendChild(r);
      });
      var end = el('div', 'row-end');
      end.appendChild(el('span', '', UI.waits));
      var apply = el('button', 'btn primary sm', UI.apply);
      apply.type = 'button';
      end.appendChild(apply);
      card.appendChild(end);
      log.appendChild(card);
      drawWeek(planned, marks, was);
      return new Promise(function (ok, stop) {
        var timer = setTimeout(go, reduced ? 2500 : 4200);
        function go() {
          clearTimeout(timer);
          if (token !== run) { stop('stale'); return; }
          end.textContent = '';
          end.appendChild(el('span', 'applied', UI.applied));
          ok();
        }
        apply.addEventListener('click', go);
      });
    }).then(function () {
      Object.keys(marks).forEach(function (d) { marks[d] = 'changed'; });
      week = planned;
      drawWeek(week, marks, was);
      return typing(token, 700);
    }).then(function () {
      say(sc.done);
      return wait(1600, token);
    }).then(function () {
      log.appendChild(el('div', 'when', UI.morning.replace('{day}', NAMES[story.after])));
      // Everything before that morning has happened.
      var upto = DAYS.indexOf(story.after);
      var passed = {};
      DAYS.slice(0, upto).forEach(function (d) {
        if (!week[d].rest && !week[d].quiet) passed[d] = Object.assign({}, week[d], { done: true });
      });
      week = merge(week, passed);
      drawWeek(week, marks, was);
      return wait(500, token);
    }).then(function () {
      say(story.said, true);
      return typing(token, 1300);
    }).then(function () {
      say(story.afterReply);
      Object.keys(story.afterPlan).forEach(function (d) {
        if (!was[d]) was[d] = before(week[d], story.afterPlan[d]);
        marks[d] = 'changed';
      });
      week = merge(week, story.afterPlan);
      drawWeek(week, marks, was);
      var again = el('button', 'btn ghost sm demo-replay', UI.again);
      again.type = 'button';
      again.addEventListener('click', function () { play(optId); });
      root.querySelector('.demo-chat').appendChild(again);
    }).catch(function (e) { if (e !== 'stale') throw e; });
  }

  tabs.forEach(function (b) {
    b.addEventListener('click', function () { setScenario(b.dataset.story); play(SCENARIOS[current].first); });
  });

  // A shared link can open on a story: ?story=bouldering. Nothing about the visitor is used.
  var asked = (new URLSearchParams(location.search).get('story') || '').toLowerCase();
  if (SCENARIOS[asked]) current = asked;
  setScenario(current);

  // Otherwise start when the demo scrolls into view, once.
  if ('IntersectionObserver' in window) {
    var seen = new IntersectionObserver(function (entries) {
      if (!entries.some(function (x) { return x.isIntersecting; })) return;
      seen.disconnect();
      if (!started) play(SCENARIOS[current].first);
    }, { threshold: 0.35 });
    seen.observe(root);
  }
})();
