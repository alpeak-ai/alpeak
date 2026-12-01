// Opens Paddle's checkout for the transaction in ?_ptxn= (app/billing/paddle.py). The
// server created that transaction with the person's id in it; this page only shows it.
(function () {
  var fr = (navigator.language || '').toLowerCase().indexOf('fr') === 0
  var words = fr
    ? { opening: 'Ouverture du paiement…', off: 'Les paiements ne sont pas disponibles pour le moment.', back: 'Retour à Alpeak' }
    : { opening: 'Opening the checkout…', off: "Payments aren't available right now.", back: 'Back to Alpeak' }
  if (fr) document.documentElement.lang = 'fr'
  var status = document.getElementById('status')
  var back = document.getElementById('back')
  status.textContent = words.opening
  back.textContent = words.back
  var home = window.location.origin + '/settings'

  function unavailable() { status.textContent = words.off }

  if (!window.Paddle || !/[?&]_ptxn=txn_/.test(window.location.search)) { unavailable(); return }
  fetch('/api/billing/config', { headers: { Accept: 'application/json' } })
    .then(function (r) { return r.ok ? r.json() : null })
    .then(function (cfg) {
      if (!cfg || cfg.provider !== 'paddle' || !cfg.client_token) { unavailable(); return }
      if (cfg.environment === 'sandbox') window.Paddle.Environment.set('sandbox')
      window.Paddle.Initialize({
        token: cfg.client_token,
        checkout: { settings: { displayMode: 'overlay', successUrl: home + '?paid=1' } },
        eventCallback: function (e) {
          // Closed without paying: back to the app.
          if (e && e.name === 'checkout.closed') window.location.assign(home)
        },
      })
    })
    .catch(unavailable)
})()
