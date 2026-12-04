// The waiting-list form on the landing page. A file, not an inline script, so the page
// runs under a Content-Security-Policy with script-src 'self' (nginx, site/build.mjs).
// Sign-ups go to the app's waiting list (POST /api/waitlist, same address as this page).
// Its messages, in English; a translated page sets window.ALPEAK_TEXT.signup first
// (fr/text.js). The list's own refusals (403, 503) come back in English, so a translation
// gives its own words for those too.
var SIGNUP = Object.assign({
  invalid: 'Please enter a valid email address.',
  tooMany: 'Too many tries. Please try again in a little while.',
  later: 'Please try again later.',
  ourSide: 'Something went wrong on our side. Please try again later.',
  offline: "Couldn't reach us. Check your connection and try again.",
  robot: '', busy: ''
}, (window.ALPEAK_TEXT && window.ALPEAK_TEXT.signup) || {});
document.querySelectorAll('form.waitlist').forEach(function (form) {
  var input = form.querySelector('input[type=email]');
  var trap = form.querySelector('input[name=website]');
  var button = form.querySelector('button[type=submit]');
  var error = form.querySelector('.signup-error');
  function fail(text) { error.textContent = text; form.classList.add('failed'); }
  form.addEventListener('submit', function (e) {
    e.preventDefault();
    form.classList.remove('failed');
    if (!input.value || !input.checkValidity()) { input.focus(); fail(SIGNUP.invalid); return; }
    button.disabled = true;
    var human = form.querySelector('[name="cf-turnstile-response"]');
    fetch('/api/waitlist', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      // Turnstile's token, when the public site has the check turned on (site/build.mjs).
      body: JSON.stringify({ email: input.value, website: trap.value, turnstile: human ? human.value : '' })
    }).then(function (res) {
      if (res.ok) { form.classList.add('sent'); return; }
      if (res.status === 422) fail(SIGNUP.invalid);
      else if (res.status === 429) fail(SIGNUP.tooMany);
      else if (res.status === 403 && SIGNUP.robot) fail(SIGNUP.robot);
      else if (res.status === 503 && SIGNUP.busy) fail(SIGNUP.busy);
      else if (res.status === 403 || res.status === 503) return res.json().then(function (b) { fail(b.detail); }, function () { fail(SIGNUP.later); });
      else fail(SIGNUP.ourSide);
    }).catch(function () {
      fail(SIGNUP.offline);
    }).then(function () {
      button.disabled = false;
      if (human && window.turnstile && !form.classList.contains('sent')) window.turnstile.reset(form.querySelector('.cf-turnstile'));
    });
  });
});
