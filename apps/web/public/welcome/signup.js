// The waiting-list form on the landing page. A file, not an inline script, so the page
// runs under a Content-Security-Policy with script-src 'self' (nginx, site/build.mjs).
// Sign-ups go to the app's waiting list (POST /api/waitlist, same address as this page).
document.querySelectorAll('form.waitlist').forEach(function (form) {
  var input = form.querySelector('input[type=email]');
  var trap = form.querySelector('input[name=website]');
  var button = form.querySelector('button[type=submit]');
  var error = form.querySelector('.signup-error');
  function fail(text) { error.textContent = text; form.classList.add('failed'); }
  form.addEventListener('submit', function (e) {
    e.preventDefault();
    form.classList.remove('failed');
    if (!input.value || !input.checkValidity()) { input.focus(); fail('Please enter a valid email address.'); return; }
    button.disabled = true;
    var human = form.querySelector('[name="cf-turnstile-response"]');
    fetch('/api/waitlist', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      // Turnstile's token, when the public site has the check turned on (site/build.mjs).
      body: JSON.stringify({ email: input.value, website: trap.value, turnstile: human ? human.value : '' })
    }).then(function (res) {
      if (res.ok) { form.classList.add('sent'); return; }
      if (res.status === 422) fail('Please enter a valid email address.');
      else if (res.status === 429) fail('Too many tries. Please try again in a little while.');
      else if (res.status === 403 || res.status === 503) return res.json().then(function (b) { fail(b.detail); }, function () { fail('Please try again later.'); });
      else fail("Something went wrong on our side. Please try again later.");
    }).catch(function () {
      fail("Couldn't reach us. Check your connection and try again.");
    }).then(function () {
      button.disabled = false;
      if (human && window.turnstile && !form.classList.contains('sent')) window.turnstile.reset(form.querySelector('.cf-turnstile'));
    });
  });
});
