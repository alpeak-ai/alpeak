// Seeds the test API the app talks to (Maestro runScript, GraalJS: `http`, `output`).
// API_URL is passed with `maestro test -e API_URL=...` and is the address the machine
// running Maestro uses (localhost), not the one inside the emulator.
var API = API_URL
var H = { 'Content-Type': 'application/json' }

function call(method, path, body) {
  var opts = { headers: H }
  // Maestro's http.post refuses a POST without a body.
  if (method !== 'GET') opts.body = JSON.stringify(body === undefined ? {} : body)
  var res = method === 'GET' ? http.get(API + path, opts) : http.post(API + path, opts)
  if (res.status >= 300) throw new Error(method + ' ' + path + ' -> ' + res.status + ': ' + res.body)
  // JSON.parse, not Maestro's json(): its arrays have no .length (the setup answers
  // read the multi-pick suggestions from one).
  return JSON.parse(res.body)
}

// A brand-new athlete every flow: the app's own wipe endpoint, as in the browser tests.
call('POST', '/debug/wipe')

if (MODE !== 'fresh') {
  // Past the welcome and through setup with the first tap answer (multi-picks keep their
  // suggestion): the same taps the app sends, no model needed.
  call('POST', '/onboarding/welcome', { choice: 'skip' })
  var conversation = null
  for (var i = 0; i < 20; i++) {
    var state = call('GET', '/onboarding')
    var q = state.question
    if (!q) break
    var values
    if (q.multi && q.preselected && q.preselected.length) {
      values = q.preselected
    } else {
      var plain = q.choices.filter(function (c) { return !c.keyboard && !c.opens })
      values = [plain[0].value]
    }
    var r = call('POST', '/chat', {
      message: 'answer', conversation_id: conversation,
      onboarding: { kind: 'answer', step: q.step, values: values },
    })
    conversation = r.conversation_id
  }
  // Setup builds the plan with its last answer.
  if (!(call('GET', '/plans').length > 0)) throw new Error('no plan was built')
  if (MODE === 'workout today') {
    // A plan built on a Sunday starts on Monday.
    var plan = call('GET', '/plans').pop()
    var sessions = []
    plan.blocks.forEach(function (b) { b.weeks.forEach(function (w) { sessions = sessions.concat(w.sessions) }) })
    sessions.sort(function (x, y) { return x.date < y.date ? -1 : 1 })
    var today = new Date().toISOString().slice(0, 10)
    if (sessions[0].date !== today) call('POST', '/plans/' + plan.id + '/sessions/' + sessions[0].id + '/move', { new_date: today })
  }
  output.seeded = 'plan'
} else {
  output.seeded = 'fresh'
}
