/* Carry prompt + reference photos across Pictures / Videos / Characters.
 * Each page registers an adapter; state lives in localStorage so it survives
 * tab switches (Studios iframes) and page loads. */
(function () {
  var KEY = 'pf_carry_v1';
  var adapters = [];
  var applying = false;

  function sigOf(s) {
    return (s.prompt || '') + '|' + (s.refs || []).map(function (r) {
      return r ? r.length + ':' + r.slice(-40) : '';
    }).join(',');
  }
  function read() {
    try { return JSON.parse(localStorage.getItem(KEY) || 'null'); } catch (e) { return null; }
  }
  function collect(a) {
    var refs = a.getRefs().filter(Boolean).map(function (r) { return r.url || r.preview || ''; }).filter(Boolean);
    return { prompt: a.getPrompt(), refs: refs };
  }
  function save(s) {
    try { localStorage.setItem(KEY, JSON.stringify(s)); }
    catch (e) { // too big for storage: keep links only
      try { localStorage.setItem(KEY, JSON.stringify({ prompt: s.prompt, refs: s.refs.filter(function (u) { return /^https?:/.test(u); }) })); } catch (e2) {}
    }
  }
  function toRef(u) {
    if (/^https?:/.test(u)) return Promise.resolve({ kind: 'url', url: u, preview: u });
    return fetch(u).then(function (r) { return r.blob(); }).then(function (b) {
      var f = new File([b], 'reference.png', { type: b.type || 'image/png' });
      return { kind: 'file', file: f, preview: u };
    });
  }
  function apply(a, s) {
    if (!s) return;
    var cur = collect(a);
    if (sigOf(cur) === sigOf({ prompt: s.prompt, refs: (s.refs || []).slice(0, a.max) })) return;
    applying = true;
    if (typeof s.prompt === 'string' && a.getPrompt() !== s.prompt) a.setPrompt(s.prompt);
    Promise.all((s.refs || []).slice(0, a.max).map(toRef)).then(function (refs) {
      a.setRefs(refs);
    }).catch(function () {}).then(function () {
      a._sig = sigOf(collect(a));
      applying = false;
    });
  }

  window.pfCarry = {
    register: function (a) {
      adapters.push(a);
      var s = read();
      if (s && (s.prompt || (s.refs && s.refs.length))) apply(a, s);
      else a._sig = sigOf(collect(a));
    }
  };
  setInterval(function () {
    if (applying || !adapters.length) return;
    // the adapter the user is touching = the one whose state changed
    for (var i = 0; i < adapters.length; i++) {
      var c = collect(adapters[i]);
      if (sigOf(c) !== adapters[i]._sig) { adapters[i]._sig = sigOf(c); save(c); adapters.forEach(function (o) { if (o !== adapters[i]) apply(o, c); }); return; }
    }
  }, 800);
  // Save the moment the page is leaving. The 800ms poll alone loses a prompt or
  // reference added just before switching Photos <-> Videos (a full page load),
  // which is exactly when carry matters most. Flush synchronously here.
  function flushNow() {
    if (applying || !adapters.length) return;
    var best = null;
    for (var i = 0; i < adapters.length; i++) {
      var c = collect(adapters[i]);
      if (sigOf(c) !== adapters[i]._sig) { adapters[i]._sig = sigOf(c); save(c); return; }
      if (!best && (c.prompt || (c.refs && c.refs.length))) best = c;
    }
    if (best) save(best);
  }
  window.addEventListener('pagehide', flushNow);
  window.addEventListener('beforeunload', flushNow);
  document.addEventListener('visibilitychange', function () {
    if (document.visibilityState === 'hidden') flushNow();
  });
  window.addEventListener('storage', function (e) {
    if (e.key !== KEY) return;
    var s = read();
    adapters.forEach(function (a) { apply(a, s); });
  });
})();
