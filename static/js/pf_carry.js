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

/* ── Last-10 recent strip ──────────────────────────────────────────────
 * Photos page: your last 10 pictures. Videos page: your last 10 videos.
 * Tap a tile to drop that generation's prompt back in (and, on Photos, load
 * its image as a reference) so "try again" is one tap. Lives here because this
 * file already loads on both studio pages. */
(function () {
  if (window.__pfRecentStrip) return; window.__pfRecentStrip = 1;

  function ready(fn) {
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', fn);
    else fn();
  }
  function kind(t, u) {
    t = String(t || '').toLowerCase(); u = String(u || '');
    if (t.indexOf('char') >= 0) return 'character';
    if (t.indexOf('video') >= 0 || /\.(mp4|webm|mov)(\?|$)/i.test(u)) return 'video';
    return 'picture';
  }

  ready(function () {
    if (document.getElementById('pf-recent-strip')) return;
    var path = location.pathname || '';
    var mode = /\/videos\b/.test(path) ? 'video'
             : /\/photos\b/.test(path) ? 'picture'
             : null;
    if (!mode) {
      if (document.getElementById('vid-prompt') && !document.getElementById('img-prompt')) mode = 'video';
      else if (document.getElementById('img-prompt') && !document.getElementById('vid-prompt')) mode = 'picture';
    }
    if (!mode) return; // not a single-kind studio page

    var ta = document.getElementById(mode === 'video' ? 'vid-prompt' : 'img-prompt');
    if (!ta) return;

    var strip = document.createElement('div');
    strip.id = 'pf-recent-strip';
    strip.style.cssText = 'margin:10px 0 4px;';
    var head = document.createElement('div');
    head.textContent = mode === 'video' ? 'Your last 10 videos' : 'Your last 10 pictures';
    head.style.cssText = 'font:700 .72rem/1 Rajdhani,sans-serif;letter-spacing:.08em;text-transform:uppercase;color:var(--accent-2,#c084fc);margin:0 0 6px;';
    var row = document.createElement('div');
    row.style.cssText = 'display:flex;gap:8px;overflow-x:auto;padding-bottom:4px;';
    strip.appendChild(head); strip.appendChild(row);

    // place the strip just above the prompt's panel (fall back to the textarea)
    var anchor = ta.closest('.studio-panel') || ta.closest('.container') || ta.parentNode;
    if (anchor && anchor.parentNode) anchor.parentNode.insertBefore(strip, anchor);
    else ta.parentNode.insertBefore(strip, ta);

    function reuse(g) {
      var u = g.output_url || g.preview_url || '';
      try {
        ta.value = g.prompt || '';
        ta.dispatchEvent(new Event('input', { bubbles: true }));
      } catch (e) {}
      // Photos: also load the picture back as a reference. Videos: prompt only
      // (a past clip isn't an image reference).
      if (mode === 'picture' && u && typeof window.photoAddUrl === 'function') {
        try { window.photoAddUrl(u); } catch (e) {}
      }
      try { ta.focus(); ta.scrollIntoView({ behavior: 'smooth', block: 'center' }); } catch (e) {}
    }

    function render(rows) {
      var want = mode; // 'video' | 'picture'
      var items = (Array.isArray(rows) ? rows : []).filter(function (g) {
        var u = g.output_url || g.preview_url || '';
        if (!u || !/^https?:|^\//.test(u)) return false;
        if (/pending|failed/.test(String(g.type || ''))) return false;
        return kind(g.type, u) === want;
      }).slice(0, 10);
      if (!items.length) { strip.style.display = 'none'; return; }
      row.innerHTML = '';
      items.forEach(function (g) {
        var u = g.output_url || g.preview_url;
        var cell = document.createElement('button');
        cell.type = 'button';
        cell.title = (g.prompt || '') + '\nTap to reuse';
        cell.style.cssText = 'flex:0 0 auto;width:72px;height:72px;border-radius:10px;overflow:hidden;border:1px solid var(--border-2,#3a3350);background:#04090d;padding:0;cursor:pointer;';
        var m;
        if (want === 'video') { m = document.createElement('video'); m.src = u; m.muted = true; m.preload = 'metadata'; m.playsInline = true; }
        else { m = document.createElement('img'); m.src = g.preview_url || u; m.loading = 'lazy'; m.alt = ''; }
        m.style.cssText = 'width:100%;height:100%;object-fit:cover;display:block;';
        cell.appendChild(m);
        cell.addEventListener('click', function () { reuse(g); });
        row.appendChild(cell);
      });
    }

    fetch('/percfectstudios/library', { credentials: 'same-origin', headers: { Accept: 'application/json' } })
      .then(function (r) { if (r.status === 401 || r.redirected) throw 'login'; return r.json(); })
      .then(render)
      .catch(function () { strip.style.display = 'none'; });
  });
})();
