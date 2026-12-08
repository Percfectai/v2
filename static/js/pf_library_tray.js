// Library button on every page: the spinning crown, bottom right. Tap it for your last 10 creations
// (pictures, videos, characters) and a link to the full Library. Normal site only: spicy never shows here.
(function () {
  'use strict';
  if (window.__pfTray) return; window.__pfTray = 1;
  if (window.self !== window.top) return; // inside Percfect Studios: the outer page owns the button
  var css = document.createElement('style');
  css.textContent =
    '.pf-libfab{position:fixed;right:22px;bottom:calc(22px + env(safe-area-inset-bottom,0px));z-index:1001;width:60px;height:60px;border-radius:50%;display:grid;place-items:center;cursor:pointer;perspective:420px;background:rgba(10,18,27,.9);border:1px solid #263d52;box-shadow:0 12px 30px rgba(0,0,0,.55),0 0 22px rgba(160,92,255,.4)}' +
    '.pf-libfab:hover{border-color:#a05cff}.pf-libfab img{width:40px;animation:pfSpinY 6s linear infinite;filter:drop-shadow(0 0 8px rgba(160,92,255,.6))}' +
    '@keyframes pfSpinY{from{transform:rotateY(0)}to{transform:rotateY(360deg)}}@media(prefers-reduced-motion:reduce){.pf-libfab img{animation:none}}' +
    '.pf-tray{position:fixed;right:22px;bottom:96px;z-index:1001;width:min(420px,calc(100vw - 28px));max-height:70vh;overflow:auto;padding:16px;border-radius:18px;background:rgba(10,18,27,.98);border:1px solid #263d52;box-shadow:0 20px 46px rgba(0,0,0,.7);color:#eef4f9;font-family:Inter,system-ui,sans-serif}' +
    '.pf-tray[hidden]{display:none}.pf-tray h4{margin:0 0 10px;font:800 14px Orbitron,Rajdhani,sans-serif;letter-spacing:.06em;color:#c9a3ff}' +
    '.pf-tray .g{display:grid;grid-template-columns:repeat(5,minmax(0,1fr));gap:8px}' +
    '.pf-tray .it{position:relative;aspect-ratio:1;border-radius:10px;overflow:hidden;border:1px solid #263d52;background:#04090d;display:block}' +
    '.pf-tray .it img,.pf-tray .it video{width:100%;height:100%;object-fit:cover;display:block}' +
    '.pf-tray .it b{position:absolute;left:4px;bottom:3px;font:700 10px Rajdhani,sans-serif;color:#fff;text-shadow:0 1px 3px #000;text-transform:uppercase}' +
    '.pf-tray .all{display:block;margin-top:12px;text-align:center;padding:10px;border-radius:12px;text-decoration:none;font:700 14px Rajdhani,sans-serif;letter-spacing:.05em;color:#07131f;background:linear-gradient(180deg,#ffeaa5,#e0a94e)}' +
    '.pf-tray p{margin:4px 0;color:#8aa0b2;font-size:14px}';
  document.head.appendChild(css);
  // reuse a page's own crown button if it has one, so there is never two
  var fab = document.getElementById('libBtn') || document.querySelector('.libfab');
  if (fab) { var c = fab.cloneNode(true); fab.replaceWith(c); fab = c; fab.classList.add('pf-libfab'); }
  else {
    fab = document.createElement('button'); fab.className = 'pf-libfab'; fab.type = 'button';
    fab.innerHTML = '<img src="/static/layouts/percfect-site/home/crownp.png" alt="">';
    document.body.appendChild(fab);
  }
  fab.setAttribute('aria-label', 'Your recent creations'); fab.removeAttribute('href');
  var tray = document.createElement('div'); tray.className = 'pf-tray'; tray.hidden = true;
  tray.innerHTML = '<h4>RECENT CREATIONS</h4><div class="g"></div><a class="all" href="/library">Open full Library</a>';
  document.body.appendChild(tray);
  var grid = tray.querySelector('.g'), loaded = 0;
  function kind(t, u) {
    t = String(t || '').toLowerCase();
    if (t.indexOf('char') >= 0) return 'character';
    if (t.indexOf('video') >= 0 || /\.(mp4|webm|mov)(\?|$)/i.test(u)) return 'video';
    return 'picture';
  }
  function load() {
    grid.innerHTML = '<p>Loading…</p>';
    fetch('/percfectstudios/library', { credentials: 'same-origin', headers: { Accept: 'application/json' } })
      .then(function (r) {
        if (r.status === 401 || r.redirected) throw 'login';
        return r.json();
      })
      .then(function (rows) {
        var items = (Array.isArray(rows) ? rows : []).filter(function (g) {
          var u = g.output_url || g.preview_url || '', t = String(g.type || '');
          return u && /^https?:|^\//.test(u) && !/pending|failed/.test(t);
        }).slice(0, 10);
        grid.innerHTML = '';
        if (!items.length) { grid.outerHTML = '<p>Nothing yet — make your first picture, video or character.</p>'; return; }
        items.forEach(function (g) {
          var u = g.output_url || g.preview_url, k = kind(g.type, u);
          var a = document.createElement('a'); a.className = 'it'; a.href = '/library'; a.title = g.prompt || '';
          var m;
          if (k === 'video') { m = document.createElement('video'); m.src = u; m.muted = true; m.preload = 'metadata'; m.playsInline = true; }
          else { m = document.createElement('img'); m.src = g.preview_url || u; m.loading = 'lazy'; m.alt = ''; }
          var b = document.createElement('b'); b.textContent = k;
          a.appendChild(m); a.appendChild(b); grid.appendChild(a);
        });
        loaded = 1;
      })
      .catch(function (e) {
        grid.innerHTML = e === 'login'
          ? '<p><a href="/login?next=' + encodeURIComponent(location.pathname) + '" style="color:#c9a3ff">Login</a> to see your creations.</p>'
          : '<p>Couldn’t load your creations right now.</p>';
      });
  }
  fab.addEventListener('click', function (e) {
    e.preventDefault(); e.stopPropagation();
    tray.hidden = !tray.hidden; if (!tray.hidden) load();
  }, true);
  document.addEventListener('click', function (e) { if (!tray.hidden && !tray.contains(e.target)) tray.hidden = true; });
  window.addEventListener('pf:credits-changed', function () { loaded = 0; });
})();
