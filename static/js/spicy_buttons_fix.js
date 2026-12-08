// Spicy buttons: Photos, Videos, Extend.
// Up to 10 creations can run at the same time. Each one is sent to the server right away
// (it picks the settings for the choices made), tracked in a small panel, and when it is done a
// pop-up says where to find it. Nothing here ever names the technology behind a generator.
// Credits come from /api/price (4x provider cost, 1 credit = 1 cent).
(function () {
  'use strict';
  var VAULT_HOST = 'pornvault.si';
  var VAULT_URL = 'https://' + VAULT_HOST;
  var VAULT_NAME = VAULT_HOST;
  // pornvault.si serves a copy of this page. There the creation is already in the Library on
  // the same site, so never point people at the vault again: link to /library/ in place.
  var ON_VAULT = String(location.hostname || '').toLowerCase().replace(/^www\./, '') === VAULT_HOST;
  var MAX_RUNNING = 10;
  var POLL_MS = 4000;
  var GIVE_UP_MS = 45 * 60 * 1000;

  // ── Percfect-branded error messages ─────────────────────────
  // Never expose "xAI", "SpicyAPI", or provider names to users.
  var ERROR_MAP = {
    content_rejected:    'Content was moderated. Use Spicy Generate for unrestricted results.',
    timeout:             'Generation timed out — try a shorter duration or simpler prompt.',
    generation_failed:   'Generation failed — try different settings or a different prompt.',
    invalid_request:     'Something was wrong with the request. Check your inputs and try again.',
    unsupported_combination: 'This combination of settings isn\'t supported right now.',
    rate_limited:        'Too many requests — wait a moment and try again.',
    upstream_unavailable:'Our rendering service is briefly unavailable. Try again in a minute.',
    upstream_failed:     'Rendering hit an issue on our end. Try again in a moment.',
    invalid_asset:       'The uploaded file couldn\'t be processed. Try re-uploading it.',
    insufficient_balance:'Not enough credits. Top up your balance to continue.',
    budget_reached:      'Your spending limit has been reached.',
    model_unavailable:   'This generator is temporarily offline. Try again shortly.',
  };

  function friendlyError(raw) {
    if (!raw) return 'Generation failed. Please try again.';
    var s = String(raw).toLowerCase();
    // Match known error codes
    for (var code in ERROR_MAP) {
      if (s.indexOf(code) !== -1) return ERROR_MAP[code];
    }
    // Match HTTP-level errors by keyword
    if (s.indexOf('insufficient balance') !== -1 || s.indexOf('40201') !== -1)
      return ERROR_MAP.insufficient_balance;
    if (s.indexOf('budget') !== -1 || s.indexOf('40202') !== -1)
      return ERROR_MAP.budget_reached;
    if (s.indexOf('unavailable') !== -1 || s.indexOf('50301') !== -1)
      return ERROR_MAP.model_unavailable;
    if (s.indexOf('credentials') !== -1 || s.indexOf('401') !== -1)
      return 'Session expired — please refresh the page and log in again.';
    if (s.indexOf('restricted') !== -1 || s.indexOf('403') !== -1)
      return 'Your account can\'t use this feature right now.';
    // Strip any provider names from the raw message as a last resort
    var cleaned = String(raw)
      .replace(/spicyapi/gi, 'Percfect')
      .replace(/spicy\s*api/gi, 'Percfect')
      .replace(/xai/gi, 'our service')
      .replace(/alibaba/gi, '')
      .replace(/wan[\s-]*[\d.]+[a-z-]*/gi, '')
      .replace(/\s{2,}/g, ' ')
      .trim();
    return cleaned || 'Generation failed. Please try again.';
  }

  // ── References and live prices ──────────────────────────────
  // photoRefs / videoRefs are the page's slot arrays: {kind:'file'|'url', file?, url?, preview}
  function refUrls(slots) {
    var out = [], files = 0;
    (slots || []).forEach(function (r) {
      if (!r) return;
      var u = r.url || (r.preview && /^https?:/.test(String(r.preview)) ? r.preview : '');
      if (u) out.push(u); else files++;
    });
    return { urls: out, files: files };
  }
  function photoSlots() { try { return photoRefs; } catch (e) { return []; } }
  function videoSlots() { try { return videoRefs; } catch (e) { return []; } }

  // The page keeps the chosen seconds in _duration (generate) and _extendSec (extend).
  function getDuration(prefix) {
    if (prefix === 'extend') { try { return parseInt(window._extendSec, 10) || 6; } catch (e) {} }
    try { return parseInt(window._duration, 10) || 6; } catch (e) {}
    return 6;
  }

  // Labels come from price_labels.js (/api/price): same numbers the server charges.
  function refreshPrices() { if (window.PercfectPrices) PercfectPrices.refresh(); }
  var updateSpicyImgLabel = refreshPrices, updateSpicyVidLabel = refreshPrices, updateSpicyExtLabel = refreshPrices;


  // ── Sending a creation ──────────────────────────────────────
  function postSpicy(kind, extra) {
    var body = JSON.stringify(Object.assign({ kind: kind }, extra || {}));
    return fetch('/percfectstudios/generate-spicy', {
      method: 'POST', body: body, credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
    }).then(function (r) { return r.json().then(function (d) { return { ok: r.ok, status: r.status, data: d }; }); });
  }

  // ── Tray (running creations), toast and ready pop-up ────────
  var jobs = [], seq = 0, timer = null, readyNow = 0;
  var tray, trayList, toastEl, modal;

  function css() {
    if (document.getElementById('spicy-ui-css')) return;
    var s = document.createElement('style'); s.id = 'spicy-ui-css';
    s.textContent =
      '#spicyTray{position:fixed;right:16px;top:76px;width:270px;max-width:calc(100vw - 32px);z-index:1500;background:rgba(6,12,20,.96);border:1px solid rgba(57,192,230,.4);border-radius:14px;box-shadow:0 12px 36px rgba(0,0,0,.55);font-family:Rajdhani,system-ui,sans-serif;color:#eef4f9;display:none}' +
      '#spicyTray .th{display:flex;justify-content:space-between;padding:10px 12px;font-weight:700;letter-spacing:.06em;font-size:.85rem;border-bottom:1px solid rgba(57,192,230,.2)}' +
      '#spicyTray .j{padding:9px 12px;border-bottom:1px solid rgba(57,192,230,.12);font-size:.88rem}' +
      '#spicyTray .j:last-child{border-bottom:0}#spicyTray .jt{display:flex;justify-content:space-between;gap:8px}' +
      '#spicyTray .jm{color:#8aa0b2;font-size:.78rem;margin-top:2px}#spicyTray .jm.bad{color:#ffb3b3}#spicyTray .jm.ok{color:#9be7b4}' +
      '#spicyTray .bar{height:5px;border-radius:99px;background:#0f1a26;margin-top:6px;overflow:hidden}#spicyTray .bar i{display:block;height:100%;width:0;background:linear-gradient(90deg,#39c0e6,#2b7fd4);transition:width .4s}' +
      '#spicyTray .x{background:none;border:0;color:#8aa0b2;cursor:pointer;font-size:1rem}' +
      '#spicyToast{position:fixed;left:50%;bottom:90px;transform:translateX(-50%);z-index:1600;max-width:min(92vw,460px);padding:10px 16px;border-radius:12px;background:#0b2236;border:1px solid #39c0e6;color:#fff;font:700 .95rem Rajdhani,system-ui,sans-serif;display:none;text-align:center}' +
      '#spicyToast.bad{border-color:#ff6b6b;background:#2a1216}' +
      '#spicyModal{position:fixed;inset:0;z-index:2200;background:rgba(0,0,0,.7);display:none;place-items:center;padding:16px;font-family:Rajdhani,system-ui,sans-serif}' +
      '#spicyModal .card{width:min(440px,100%);background:#0a121b;border:1px solid #39c0e6;border-radius:18px;padding:22px;color:#eef4f9;box-shadow:0 20px 60px rgba(0,0,0,.6)}' +
      '#spicyModal h3{font-size:1.5rem;margin:0 0 8px;letter-spacing:.02em}#spicyModal p{color:#c4d3df;line-height:1.5;margin:0 0 10px}' +
      '#spicyModal ol{margin:0 0 14px 18px;color:#c4d3df;line-height:1.6}#spicyModal ol b{color:#fff}' +
      '#spicyModal .row{display:flex;gap:10px;flex-wrap:wrap}#spicyModal a,#spicyModal button{flex:1;text-align:center;padding:11px 14px;border-radius:10px;font-weight:700;font-size:1rem;cursor:pointer;text-decoration:none;border:1px solid rgba(57,192,230,.5);background:transparent;color:#bfefff;font-family:inherit}' +
      '#spicyModal a.go{background:linear-gradient(135deg,#39c0e6,#2b7fd4);border:0;color:#fff}';
    document.head.appendChild(s);
  }
  function ui() {
    if (tray) return;
    css();
    tray = document.createElement('div'); tray.id = 'spicyTray';
    tray.innerHTML = '<div class="th"><span id="spicyTrayTitle">Creations</span><button class="x" id="spicyTrayClear" title="Clear finished">Clear</button></div><div id="spicyTrayList"></div>';
    document.body.appendChild(tray); trayList = tray.querySelector('#spicyTrayList');
    tray.querySelector('#spicyTrayClear').onclick = function () { jobs = jobs.filter(function (j) { return j.state === 'running'; }); draw(); };
    toastEl = document.createElement('div'); toastEl.id = 'spicyToast'; document.body.appendChild(toastEl);
    modal = document.createElement('div'); modal.id = 'spicyModal';
    modal.innerHTML = '<div class="card" role="dialog" aria-modal="true"><h3 id="spicyModalTitle">Your creation is ready</h3>' +
      (ON_VAULT
        ? '<p>It is saved in your private <b>Library</b> on this site.</p>' +
          '<div class="row"><a class="go" href="/library/">Open My Library</a><button type="button" id="spicyModalClose">Keep creating</button></div></div>'
        : '<p>Spicy creations are private. They are kept on our companion site, not here.</p>' +
          '<ol><li>Go to <b>' + VAULT_NAME + '</b></li><li>Log in with the <b>same username and password</b> you use on PercfectAI</li><li>Open <b>My Library</b>. It is waiting there.</li></ol>' +
          '<div class="row"><a class="go" href="' + VAULT_URL + '" target="_blank" rel="noopener">Open ' + VAULT_NAME + '</a><button type="button" id="spicyModalClose">Got it</button></div></div>');
    document.body.appendChild(modal);
    modal.querySelector('#spicyModalClose').onclick = function () { modal.style.display = 'none'; readyNow = 0; };
    modal.addEventListener('click', function (e) { if (e.target === modal) { modal.style.display = 'none'; readyNow = 0; } });
  }
  function toast(msg, bad) {
    ui(); toastEl.textContent = msg; toastEl.className = bad ? 'bad' : ''; toastEl.style.display = 'block';
    clearTimeout(toast._t); toast._t = setTimeout(function () { toastEl.style.display = 'none'; }, 4200);
  }
  function draw() {
    ui();
    var running = jobs.filter(function (j) { return j.state === 'running'; }).length;
    tray.style.display = jobs.length ? 'block' : 'none';
    document.getElementById('spicyTrayTitle').textContent = running ? 'Creating ' + running + ' of ' + MAX_RUNNING + ' max' : 'Creations';
    trayList.innerHTML = '';
    jobs.forEach(function (j) {
      var d = document.createElement('div'); d.className = 'j';
      d.innerHTML = '<div class="jt"><b></b><span></span></div><div class="jm"></div>' + (j.state === 'running' ? '<div class="bar"><i></i></div>' : '');
      d.querySelector('b').textContent = j.label;
      d.querySelector('span').textContent = j.state === 'running' ? Math.round(j.pct) + '%' : j.state === 'done' ? '✓' : '✕';
      var m = d.querySelector('.jm'); m.textContent = j.msg; m.className = 'jm' + (j.state === 'failed' ? ' bad' : j.state === 'done' ? ' ok' : '');
      var bar = d.querySelector('.bar i'); if (bar) bar.style.width = j.pct + '%';
      trayList.appendChild(d);
    });
  }
  function ready() {
    ui(); readyNow++;
    document.getElementById('spicyModalTitle').textContent = readyNow > 1 ? readyNow + ' creations are ready' : 'Your creation is ready';
    modal.style.display = 'grid';
  }

  // ── Following the running creations ─────────────────────────
  function tick() {
    var running = jobs.filter(function (j) { return j.state === 'running'; });
    if (!running.length) { clearInterval(timer); timer = null; return; }
    running.forEach(function (j) {
      if (Date.now() - j.t0 > GIVE_UP_MS) { j.state = 'done'; j.msg = 'Taking longer than usual. It will appear in your library when ready.'; j.pct = 100; draw(); return; }
      fetch('/api/spicy/task-status/' + encodeURIComponent(j.id), { credentials: 'same-origin', headers: { Accept: 'application/json' } })
        .then(function (r) { return r.json(); })
        .then(function (d) {
          var st = String(d.status || '').toLowerCase();
          if (st === 'done' || st === 'succeeded' || st === 'completed') { j.state = 'done'; j.pct = 100; j.msg = 'Ready'; draw(); ready(); return; }
          if (st === 'failed' || st === 'error' || st === 'expired' || st === 'cancelled') { j.state = 'failed'; j.msg = friendlyError(d.error) + ' Credits refunded.'; draw(); return; }
          var p = Number(d.progress); if (p > 0 && p <= 1) p *= 100;
          j.pct = Math.min(95, Math.max(j.pct, isNaN(p) ? 0 : p, st === 'running' || st === 'processing' ? 30 : 12));
          j.msg = st === 'queued' || st === 'pending' ? 'In queue…' : 'Creating…';
          draw();
        })
        .catch(function () { /* network blip: keep following */ });
    });
  }


  // ── Spicy terms: shown before a person's first Spicy creation ──
  var consentOk = false;
  function askConsent() {
    return new Promise(function (resolve) {
      if (!document.getElementById('spTermsCss')) {
        var st = document.createElement('style'); st.id = 'spTermsCss';
        st.textContent =
          '.spt-back{position:fixed;inset:0;z-index:99999;background:rgba(2,6,10,.78);backdrop-filter:blur(6px);display:grid;place-items:center;padding:16px;animation:sptF .18s ease}' +
          '@keyframes sptF{from{opacity:0}to{opacity:1}}@keyframes sptU{from{transform:translateY(10px);opacity:0}to{transform:none;opacity:1}}' +
          '.spt{width:min(520px,100%);max-height:92vh;overflow:auto;background:linear-gradient(180deg,#0e1b27,#09131c);color:#eef4f9;border:1px solid #1f3547;border-radius:18px;box-shadow:0 30px 80px rgba(0,0,0,.6);padding:26px 26px 20px;font-family:inherit;animation:sptU .22s ease}' +
          '.spt-top{display:flex;align-items:center;gap:12px;margin-bottom:14px}' +
          '.spt-badge{flex:none;width:46px;height:46px;border-radius:50%;display:grid;place-items:center;font-weight:800;font-size:.95rem;letter-spacing:.02em;color:#fff;background:linear-gradient(135deg,#ee4444,#aa2222);box-shadow:0 0 0 4px rgba(238,68,68,.16)}' +
          '.spt h3{margin:0;font-size:1.3rem;font-weight:700;letter-spacing:.01em}' +
          '.spt .spt-sub{margin:2px 0 0;font-size:.85rem;color:#8aa0b2}' +
          '.spt h4{margin:16px 0 6px;font-size:.72rem;font-weight:700;letter-spacing:.14em;text-transform:uppercase;color:#8aa0b2}' +
          '.spt p{margin:0 0 8px;font-size:.9rem;line-height:1.5;color:#c9d6e0}.spt p b{color:#fff}' +
          '.spt ul{margin:0;padding:0;list-style:none}.spt li{position:relative;padding:3px 0 3px 22px;font-size:.88rem;line-height:1.45;color:#c9d6e0}' +
          '.spt li:before{content:"";position:absolute;left:3px;top:.78em;width:8px;height:8px;border-radius:50%;background:#ee4444}' +
          '.spt-checks{margin-top:16px;border-top:1px solid #1b2f40;padding-top:10px}' +
          '.spt-chk{display:flex;gap:12px;align-items:flex-start;padding:9px 2px;cursor:pointer;font-size:.88rem;line-height:1.45;color:#dbe6ee}' +
          '.spt-chk input{position:absolute;opacity:0;pointer-events:none}' +
          '.spt-box{flex:none;width:20px;height:20px;margin-top:1px;border-radius:6px;border:1.5px solid #3a566c;background:#07111a;display:grid;place-items:center;transition:.15s}' +
          '.spt-chk input:checked+.spt-box{background:linear-gradient(135deg,#ee4444,#aa2222);border-color:#ee4444}' +
          '.spt-chk input:checked+.spt-box:after{content:"";width:5px;height:10px;border:solid #fff;border-width:0 2px 2px 0;transform:rotate(45deg) translate(-1px,-1px)}' +
          '.spt-chk input:focus-visible+.spt-box{outline:2px solid #39c0e6;outline-offset:2px}' +
          '.spt a{color:#39c0e6;text-decoration:none}.spt a:hover{text-decoration:underline}' +
          '.spt-err{min-height:1.2em;margin-top:4px;font-size:.82rem;color:#ff8c8c}' +
          '.spt-actions{display:flex;gap:10px;justify-content:flex-end;margin-top:10px}' +
          '.spt-btn{padding:11px 20px;border-radius:10px;font-weight:700;font-size:.92rem;cursor:pointer;border:1px solid #2a4357;background:transparent;color:#dbe6ee;font-family:inherit}' +
          '.spt-btn:hover{border-color:#39c0e6}' +
          '.spt-yes{border:0;color:#fff;background:linear-gradient(135deg,#ee4444,#aa2222)}' +
          '.spt-yes:disabled{opacity:.4;cursor:not-allowed}.spt-yes:not(:disabled):hover{filter:brightness(1.1)}' +
          '.spt .spt-fine{margin:14px 0 0;text-align:center;font-size:.74rem;color:#6d8394}' +
          '@media(max-width:480px){.spt{padding:20px 16px 16px}.spt-actions{flex-direction:column-reverse}.spt-btn{width:100%}}';
        document.head.appendChild(st);
      }
      var box = document.createElement('div');
      box.className = 'spt-back';
      box.innerHTML =
        '<div class="spt" role="dialog" aria-modal="true" aria-labelledby="spTermsT">' +
        '<div class="spt-top"><div class="spt-badge"><svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="#fff" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 3l8 3v6c0 4.5-3.2 8.3-8 9-4.8-.7-8-4.5-8-9V6l8-3z"/><path d="M9 12l2 2 4-4"/></svg></div><div><h3 id="spTermsT">Before you continue</h3><p class="spt-sub">One quick agreement, shown once.</p></div></div>' +
        '<p><b>In plain terms:</b> PercfectAI does not generate or host this content. An outside service makes it, and it never lives on this site.</p>' +
        '<div class="spt-checks">' +
        '<label class="spt-chk"><input type="checkbox" class="spc"><span class="spt-box"></span><span>I am 18 or older.</span></label>' +
        '<label class="spt-chk"><input type="checkbox" class="spc"><span class="spt-box"></span><span>I agree not to make any harmful or illegal content.</span></label>' +
        '<label class="spt-chk"><input type="checkbox" class="spc"><span class="spt-box"></span><span>I understand that what I generate is my personal property. ' + (ON_VAULT ? 'It is kept in my private Library on this site.' : 'It is kept in my private vault on a separate domain, and I sign in there with my same login and password, found <a href="' + VAULT_URL + '" target="_blank" rel="noopener">here</a>.') + '</span></label>' +
        '</div><div class="spt-err" id="spTermsErr" role="alert"></div>' +
        '<div class="spt-actions"><button type="button" class="spt-btn" id="spTermsNo">Cancel</button><button type="button" class="spt-btn spt-yes" id="spTermsYes" disabled>I agree and continue</button></div>' +
        '<p class="spt-fine">Generate at your own risk. PercfectAI LLC is not responsible for what you create or how you use it. By continuing you agree to the <a href="/terms" target="_blank" rel="noopener">Terms</a> and <a href="/privacy" target="_blank" rel="noopener">Privacy Policy</a>.</p></div>';
      document.body.appendChild(box);
      var boxes = box.querySelectorAll('.spc'), yes = box.querySelector('#spTermsYes'), err = box.querySelector('#spTermsErr');
      function sync() {
        var all = Array.prototype.every.call(boxes, function (b) { return b.checked; });
        yes.disabled = !all;
      }
      Array.prototype.forEach.call(boxes, function (b) { b.onchange = sync; });
      function close(v) { box.remove(); resolve(v); }
      box.querySelector('#spTermsNo').onclick = function () { close(false); };
      yes.onclick = function () {
        yes.disabled = true;
        fetch('/api/spicy/consent', { method: 'POST', credentials: 'same-origin', headers: { Accept: 'application/json' } })
          .then(function (r) { return r.json(); })
          .then(function (d) { if (d && d.accepted) { consentOk = true; close(true); } else { err.textContent = (d && d.error) || "Couldn't save that. Please try again."; yes.disabled = false; } })
          .catch(function () { err.textContent = "Couldn't save that. Please try again."; yes.disabled = false; });
      };
    });
  }
  function ensureConsent() {
    if (consentOk) return Promise.resolve(true);
    return fetch('/api/spicy/consent', { credentials: 'same-origin', headers: { Accept: 'application/json' } })
      .then(function (r) { return r.status === 401 ? { accepted: true } : r.json(); })
      .then(function (d) { if (d && d.accepted) { consentOk = true; return true; } return askConsent(); })
      .catch(function () { return askConsent(); });
  }

  function launch(btn, kind, label, extras) {
    ensureConsent().then(function (ok) { if (ok) send(btn, kind, label, extras); });
  }
  function send(btn, kind, label, extras) {
    ui();
    var running = jobs.filter(function (j) { return j.state === 'running'; }).length;
    if (running >= MAX_RUNNING) { toast('You have ' + MAX_RUNNING + ' creations in progress. Wait for one to finish.', true); return; }
    var text = btn.textContent; btn.disabled = true; btn.textContent = 'Sending…';
    postSpicy(kind, extras).then(function (res) {
      if (res.status === 403 && res.data && res.data.consent_required) { consentOk = false; toast('Please accept the Spicy terms, then press the button again.', true); return; }
      if (res.status === 402) {
        // Not enough credits for the price on the button: never queue, send them to buy more.
        alert(((res.data && res.data.error) || 'Not enough credits.') + '\n\nBuy more credits to continue.');
        location.href = (res.data && res.data.redirect) || '/buy-credits';
        return;
      }
      if (!res.ok || !res.data.task_id) {
        toast(res.status === 401 ? 'Log in to make Spicy creations.' : friendlyError(res.data && res.data.error), true);
        return;
      }
      jobs.unshift({ id: res.data.task_id, label: label + ' #' + (++seq), state: 'running', pct: 8, msg: 'Sent. Creating…', t0: Date.now() });
      draw(); toast('Started. You can start another.');
      if (!timer) timer = setInterval(tick, POLL_MS);
      setTimeout(tick, 1500);
    }).catch(function () { toast('Network error. Check your connection and try again.', true); })
      .then(function () { btn.disabled = false; btn.textContent = text; refreshPrices(); });
  }

  // Pictures and clips from this computer are saved privately first, so Spicy gets a link it can read.
  window.PF_VAULT = { name: VAULT_NAME, url: VAULT_URL, here: ON_VAULT };
  function upload(file, kind) {
    return window.pfUpload ? window.pfUpload(file, kind) : Promise.reject(new Error('Not ready yet. Refresh the page.'));
  }
  function resolveRefs(slots) {
    var jobs = [];
    (slots || []).forEach(function (r) {
      if (!r) return;
      var u = r.url || (r.preview && /^https?:/.test(String(r.preview)) ? r.preview : '');
      if (u) jobs.push(Promise.resolve(u)); else if (r.file) jobs.push(upload(r.file, 'image'));
    });
    return Promise.all(jobs);
  }
  function busy(btn, word, promise) {
    var old = btn.textContent; btn.disabled = true; btn.textContent = word;
    var back = function () { btn.disabled = false; btn.textContent = old; refreshPrices(); };
    return promise.then(function (v) { back(); return v; }, function (e) { back(); throw e; });
  }
  function fail(e) { toast((e && e.message) || 'Couldn\'t upload that. Please try again.', true); }

  // ── Photos ──────────────────────────────────────────────────
  var imgBtn = document.getElementById('img-mature-btn');
  if (imgBtn) {
    imgBtn.onclick = function (e) {
      e.preventDefault();
      var prompt = (document.getElementById('img-prompt') || document.getElementById('prompt') || {}).value || '';
      busy(imgBtn, 'Uploading…', resolveRefs(photoSlots())).then(function (urls) {
        var io = (window.pfSpicyOpts ? window.pfSpicyOpts('img') : {});
        try { io.style = photoActiveStyle(); } catch (e2) {}
        try { var ar = photoAspectRatio(); if (ar) io.aspect_ratio = ar; } catch (e3) {}
        launch(imgBtn, 'image_spicy', 'Image', Object.assign({ prompt: prompt, image_urls: urls }, io));
      }).catch(fail);
    };
  }

  // ── Videos ──────────────────────────────────────────────────
  var vidBtn = document.getElementById('vid-mature-btn');
  if (vidBtn) {
    vidBtn.onclick = function (e) {
      e.preventDefault();
      var prompt = (document.getElementById('vid-prompt') || document.getElementById('prompt') || {}).value || '';
      if (!videoSlots().some(Boolean)) { toast('Add a reference image to make a Spicy video.', true); return; }
      busy(vidBtn, 'Uploading…', resolveRefs(videoSlots())).then(function (urls) {
        launch(vidBtn, 'video_spicy', 'Video', Object.assign({
          prompt: prompt, duration_seconds: getDuration('vid'), image_urls: urls,
          resolution: window._vidRes || '480p', aspect_ratio: window._vidAspect || '16:9',
        }, window.pfSpicyOpts ? window.pfSpicyOpts('vid') : {}));
      }).catch(fail);
    };
  }

  // ── Extend ──────────────────────────────────────────────────
  var extBtn = document.getElementById('extend-mature-btn');
  if (extBtn) {
    extBtn.onclick = function (e) {
      e.preventDefault();
      var prompt = (document.getElementById('extend-prompt') || document.getElementById('prompt') || {}).value || '';
      var vidUrl = '';
      var vidEl = document.getElementById('extend-preview-video') || document.getElementById('extend-drop-preview') || document.querySelector('#extend-preview video');
      if (vidEl && vidEl.src) vidUrl = vidEl.src;
      if (!vidUrl && vidEl) { var srcTag = vidEl.querySelector && vidEl.querySelector('source'); if (srcTag) vidUrl = srcTag.src || ''; }
      if (!vidUrl) vidUrl = (document.getElementById('extend-video-url') || {}).value || '';
      var picked = window._extendInput || {};
      var local = picked.file && (!vidUrl || /^blob:/.test(vidUrl));
      if (!vidUrl) vidUrl = picked.url || '';
      if (!vidUrl && !local) { toast('Load a video first before extending.', true); return; }
      busy(extBtn, 'Uploading…', local ? upload(picked.file, 'video') : Promise.resolve(vidUrl)).then(function (url) {
        launch(extBtn, 'extend_spicy', 'Extend', Object.assign({ prompt: prompt, duration_seconds: getDuration('extend'), video_url: url, resolution: window._vidRes || '480p' }, window.pfSpicyOpts ? window.pfSpicyOpts('ext') : {}));
      }).catch(fail);
    };
  }

  refreshPrices();
})();
