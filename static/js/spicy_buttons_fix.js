// Spicy buttons: Photos, Videos, Extend.
// Up to 10 creations can run at the same time. Each one is sent to the server right away
// (it picks the settings for the choices made), tracked in a small panel, and when it is done a
// pop-up says where to find it. Nothing here ever names the technology behind a generator.
// Credits come from /api/price (4x provider cost, 1 credit = 1 cent).
(function () {
  'use strict';
  var VAULT_URL = 'https://pornvault.si';
  var VAULT_NAME = 'pornvault.si';
  var MAX_RUNNING = 10;
  var POLL_MS = 4000;
  var GIVE_UP_MS = 45 * 60 * 1000;

  // ── Percfect-branded error messages ─────────────────────────
  // Never expose "xAI", "SpicyAPI", or provider names to users.
  var ERROR_MAP = {
    content_rejected:    'Your prompt was flagged by our content filter. Try rewording it.',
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
    try { if (prefix === 'extend') return parseInt(_extendSec, 10) || 6; } catch (e) {}
    try { return parseInt(_duration, 10) || 6; } catch (e) {}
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
      '<p>Spicy creations are private. They are kept on our companion site, not here.</p>' +
      '<ol><li>Go to <b>' + VAULT_NAME + '</b></li><li>Log in with the <b>same username and password</b> you use on PercfectAI</li><li>Open <b>My Library</b>. It is waiting there.</li></ol>' +
      '<div class="row"><a class="go" href="' + VAULT_URL + '" target="_blank" rel="noopener">Open ' + VAULT_NAME + '</a><button type="button" id="spicyModalClose">Got it</button></div></div>';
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
      var box = document.createElement('div');
      box.style.cssText = 'position:fixed;inset:0;z-index:99999;background:rgba(0,0,0,.72);display:grid;place-items:center;padding:16px;';
      box.innerHTML =
        '<div role="dialog" aria-modal="true" aria-labelledby="spTermsT" style="max-width:520px;width:100%;max-height:90vh;overflow:auto;background:#0b1620;color:#eef4f9;border:1px solid #263d52;border-radius:14px;padding:20px;font-family:inherit;">' +
        '<h3 id="spTermsT" style="margin:0 0 6px;font-size:1.25rem;">Before you make Spicy creations</h3>' +
        '<p style="margin:0 0 12px;font-size:.88rem;color:#8aa0b2;">Please read and check each box. You only need to do this once.</p>' +
        '<label style="display:flex;gap:10px;margin:10px 0;font-size:.9rem;line-height:1.4;"><input type="checkbox" class="spc"> <span>I am 18 or older.</span></label>' +
        '<label style="display:flex;gap:10px;margin:10px 0;font-size:.9rem;line-height:1.4;"><input type="checkbox" class="spc"> <span>I will only create content of adults. I will not create content of anyone under 18, or of a real person without their permission (no deepfakes or impersonation). I will not create anything illegal, or anything meant to harm, harass, threaten or deceive anyone. I have the right to use any reference images I add.</span></label>' +
        '<label style="display:flex;gap:10px;margin:10px 0;font-size:.9rem;line-height:1.4;"><input type="checkbox" class="spc"> <span>I understand that nothing I create is generated or hosted on PercfectAI.com. Spicy creations are made by outside services and kept in my private library on a separate site. PercfectAI LLC is not responsible for what I create or how I use it. That is entirely on me, and I agree to the <a href="/terms" target="_blank" rel="noopener" style="color:#39c0e6;">Terms</a> and <a href="/privacy" target="_blank" rel="noopener" style="color:#39c0e6;">Privacy Policy</a>. Accounts that break these rules can be closed and illegal content can be reported.</span></label>' +
        '<div id="spTermsErr" style="color:#ff8c8c;font-size:.82rem;min-height:1.1em;"></div>' +
        '<div style="display:flex;gap:10px;justify-content:flex-end;margin-top:8px;">' +
        '<button type="button" id="spTermsNo" style="padding:9px 16px;border-radius:9px;border:1px solid #263d52;background:transparent;color:#eef4f9;cursor:pointer;">Cancel</button>' +
        '<button type="button" id="spTermsYes" disabled style="padding:9px 16px;border-radius:9px;border:0;background:linear-gradient(135deg,#e44,#b22);color:#fff;font-weight:700;cursor:pointer;opacity:.5;">I agree</button></div></div>';
      document.body.appendChild(box);
      var boxes = box.querySelectorAll('.spc'), yes = box.querySelector('#spTermsYes'), err = box.querySelector('#spTermsErr');
      function sync() {
        var all = Array.prototype.every.call(boxes, function (b) { return b.checked; });
        yes.disabled = !all; yes.style.opacity = all ? '1' : '.5';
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

  // ── Photos ──────────────────────────────────────────────────
  var imgBtn = document.getElementById('img-mature-btn');
  if (imgBtn) {
    imgBtn.onclick = function (e) {
      e.preventDefault();
      var prompt = (document.getElementById('img-prompt') || document.getElementById('prompt') || {}).value || '';
      var refs = refUrls(photoSlots());
      if (refs.files) { toast('Spicy can only use references from your library or a link right now.', true); return; }
      launch(imgBtn, 'image_spicy', 'Image', { prompt: prompt, image_urls: refs.urls });
    };
  }

  // ── Videos ──────────────────────────────────────────────────
  var vidBtn = document.getElementById('vid-mature-btn');
  if (vidBtn) {
    vidBtn.onclick = function (e) {
      e.preventDefault();
      var prompt = (document.getElementById('vid-prompt') || document.getElementById('prompt') || {}).value || '';
      var refs = refUrls(videoSlots());
      if (refs.files) { toast('Spicy can only use references from your library or a link right now.', true); return; }
      if (!refs.urls.length) { toast('Add a reference image to make a Spicy video.', true); return; }
      launch(vidBtn, 'video_spicy', 'Video', {
        prompt: prompt, duration_seconds: getDuration('vid'), image_urls: refs.urls,
        resolution: window._vidRes || '480p', aspect_ratio: window._vidAspect || '16:9',
      });
    };
  }

  // ── Extend ──────────────────────────────────────────────────
  var extBtn = document.getElementById('extend-mature-btn');
  if (extBtn) {
    extBtn.onclick = function (e) {
      e.preventDefault();
      var prompt = (document.getElementById('extend-prompt') || document.getElementById('prompt') || {}).value || '';
      var vidUrl = '';
      var vidEl = document.getElementById('extend-preview-video') || document.querySelector('#extend-preview video');
      if (vidEl && vidEl.src) vidUrl = vidEl.src;
      if (!vidUrl && vidEl) { var srcTag = vidEl.querySelector && vidEl.querySelector('source'); if (srcTag) vidUrl = srcTag.src || ''; }
      if (!vidUrl) vidUrl = (document.getElementById('extend-video-url') || {}).value || '';
      if (!vidUrl) { toast('Load a video first before extending.', true); return; }
      launch(extBtn, 'extend_spicy', 'Extend', { prompt: prompt, duration_seconds: getDuration('extend'), video_url: vidUrl, resolution: window._vidRes || '480p' });
    };
  }

  refreshPrices();
})();
