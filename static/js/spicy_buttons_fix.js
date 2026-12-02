// Spicy button routing — photos, videos, extend
// Regular Generate and Spicy Generate of the same kind cannot run at the same time.
// Credits come from /api/spicy/quote (4x provider cost, 1 credit = 1 cent).
(function () {
  'use strict';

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

  // ── Progress bar helpers ────────────────────────────────────
  function showProgress(prefix) {
    var wrap = document.getElementById('spicy-' + prefix + '-progress');
    var errEl = document.getElementById('spicy-' + prefix + '-error');
    if (errEl) { errEl.style.display = 'none'; errEl.textContent = ''; }
    if (wrap) {
      wrap.style.display = 'block';
      try { wrap.scrollIntoView({ behavior: 'smooth', block: 'nearest' }); } catch (_) {}
    }
    paintProgress(prefix, 0, 'Starting…');
  }

  function paintProgress(prefix, pct, label) {
    var bar = document.getElementById('spicy-' + prefix + '-bar');
    var pctEl = document.getElementById('spicy-' + prefix + '-pct');
    var labEl = document.getElementById('spicy-' + prefix + '-label');
    if (bar) bar.style.width = Math.min(100, Math.max(0, pct)) + '%';
    if (pctEl) pctEl.textContent = Math.round(pct) + '%';
    if (labEl && label) labEl.textContent = label;
  }

  function hideProgress(prefix) {
    var wrap = document.getElementById('spicy-' + prefix + '-progress');
    if (wrap) wrap.style.display = 'none';
  }

  function showError(prefix, msg) {
    var errEl = document.getElementById('spicy-' + prefix + '-error');
    if (errEl) {
      errEl.textContent = msg;
      errEl.style.display = 'block';
    }
  }

  // ── Status polling ──────────────────────────────────────────
  // Polls /api/spicy/task-status/<id> until done/failed/timeout
  function pollSpicyTask(taskId, prefix, onDone, onFail) {
    var startMs = Date.now();
    var TIMEOUT = 600000; // 10 min max
    var POLL_MS = 2000;
    var lastPct = 5;

    paintProgress(prefix, 5, 'Sent to generator…');

    var timer = setInterval(function () {
      if (Date.now() - startMs > TIMEOUT) {
        clearInterval(timer);
        paintProgress(prefix, 100, 'Timed out');
        onFail('Generation is taking too long. It may still finish — check your vault shortly.');
        return;
      }

      fetch('/api/spicy/task-status/' + encodeURIComponent(taskId), {
        credentials: 'same-origin',
        headers: { Accept: 'application/json' },
      })
        .then(function (r) { return r.json(); })
        .then(function (d) {
          var st = (d.status || '').toLowerCase();
          var msg = d.message || d.error || '';

          if (st === 'done' || st === 'succeeded' || st === 'completed') {
            clearInterval(timer);
            paintProgress(prefix, 100, 'Done — ready on your vault');
            onDone(d);
            return;
          }
          if (st === 'failed' || st === 'error' || st === 'expired' || st === 'cancelled') {
            clearInterval(timer);
            paintProgress(prefix, 100, 'Failed');
            onFail(friendlyError(d.error || d.errorCode || msg));
            return;
          }

          // Still running — update progress
          if (d.progress != null) {
            var p = Number(d.progress);
            if (p > 0 && p <= 1) p = p * 100;
            lastPct = Math.max(lastPct, p);
          }

          if (st === 'queued' || st === 'pending') {
            lastPct = Math.max(lastPct, 10);
            paintProgress(prefix, lastPct, 'In queue…');
          } else if (st === 'running' || st === 'processing') {
            lastPct = Math.max(lastPct, 30);
            paintProgress(prefix, lastPct, 'Rendering…');
          } else {
            lastPct = Math.max(lastPct, 15);
            paintProgress(prefix, lastPct, msg || 'Working…');
          }
        })
        .catch(function () {
          // Network blip — keep polling
        });
    }, POLL_MS);

    return timer;
  }

  // ── POST helper ─────────────────────────────────────────────
  function postSpicy(kind, extra) {
    var body = JSON.stringify(Object.assign({ kind: kind }, extra || {}));
    return fetch('/percfectstudios/generate-spicy', {
      method: 'POST',
      body: body,
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
    }).then(function (r) { return r.json().then(function (d) { return { ok: r.ok, data: d }; }); });
  }

  // ── Lock/unlock pairs ───────────────────────────────────────
  function lockPair(active, other) {
    if (active) active.disabled = true;
    if (other) other.disabled = true;
  }
  function unlockPair(active, other, activeLabel) {
    if (active) { active.disabled = false; active.textContent = activeLabel; }
    if (other) other.disabled = false;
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

  function getDuration(prefix) {
    var el = document.getElementById(prefix + '-duration') || document.getElementById('vid-duration');
    return parseInt((el || {}).value || '6', 10) || 6;
  }

  function setQuotedLabel(btn, base, params) {
    if (!btn) return;
    var q = Object.keys(params).map(function (k) { return k + '=' + encodeURIComponent(params[k]); }).join('&');
    fetch('/api/spicy/quote?' + q, { credentials: 'same-origin' })
      .then(function (r) { return r.json(); })
      .then(function (d) { if (d && d.credits != null && !btn.disabled) btn.textContent = base + ' (' + Number(d.credits).toLocaleString() + ')'; })
      .catch(function () {});
  }

  function updateSpicyImgLabel() {
    setQuotedLabel(imgBtn, 'Spicy Generate', { kind: 'image', refs: refUrls(photoSlots()).urls.length });
  }
  function updateSpicyVidLabel() {
    setQuotedLabel(vidBtn, 'Spicy Generate', { kind: 'video', refs: refUrls(videoSlots()).urls.length, duration: getDuration('vid') });
  }
  function updateSpicyExtLabel() {
    setQuotedLabel(extBtn, 'Spicy Extend', { kind: 'extend', duration: getDuration('extend') });
  }

  // ── Photos: Spicy Generate ─────────────────────────────────
  var imgBtn = document.getElementById('img-mature-btn');
  var imgRegBtn = document.getElementById('img-btn');
  if (imgBtn) {
    updateSpicyImgLabel();

    // Update cost when refs change
    var refObserver = new MutationObserver(updateSpicyImgLabel);
    var refContainer = document.getElementById('img-ref-slots');
    if (refContainer) refObserver.observe(refContainer, { childList: true, subtree: true, attributes: true });

    imgBtn.onclick = function (e) {
      e.preventDefault();
      var prompt = (document.getElementById('img-prompt') || document.getElementById('prompt') || {}).value || '';
      var imgRefs = refUrls(photoSlots());
      if (imgRefs.files) {
        showError('img', 'Spicy can only use references from your library or a link right now. Swap the uploaded photo for a library pick.');
        return;
      }

      var label = imgBtn.textContent;
      lockPair(imgBtn, imgRegBtn);
      showProgress('img');

      var extras = { prompt: prompt, image_urls: imgRefs.urls };

      postSpicy('image_spicy', extras).then(function (res) {
        if (!res.ok) {
          hideProgress('img');
          showError('img', friendlyError(res.data.error));
          unlockPair(imgBtn, imgRegBtn, label);
          return;
        }
        if (res.data.task_id) {
          paintProgress('img', 15, 'Accepted — generating…');
          pollSpicyTask(res.data.task_id, 'img', function () {
            // Done
            setTimeout(function () { hideProgress('img'); }, 3000);
            unlockPair(imgBtn, imgRegBtn, label);
            updateSpicyImgLabel();
            window.open('https://pornvault.si', '_blank');
          }, function (errMsg) {
            showError('img', errMsg);
            setTimeout(function () { hideProgress('img'); }, 2000);
            unlockPair(imgBtn, imgRegBtn, label);
            updateSpicyImgLabel();
          });
        } else {
          hideProgress('img');
          showError('img', friendlyError(res.data.error || 'No task ID returned'));
          unlockPair(imgBtn, imgRegBtn, label);
        }
      }).catch(function () {
        hideProgress('img');
        showError('img', 'Network error — check your connection and try again.');
        unlockPair(imgBtn, imgRegBtn, label);
        updateSpicyImgLabel();
      });
    };
  }

  // ── Videos: Spicy Generate ─────────────────────────────────
  var vidBtn = document.getElementById('vid-mature-btn');
  var vidRegBtn = document.getElementById('vid-btn');
  if (vidBtn) {
    updateSpicyVidLabel();

    // Update cost when duration changes
    var durEl = document.getElementById('vid-duration');
    if (durEl) durEl.addEventListener('change', updateSpicyVidLabel);
    var vidSlotsEl = document.getElementById('vid-ref-slots');
    if (vidSlotsEl) new MutationObserver(updateSpicyVidLabel).observe(vidSlotsEl, { childList: true, subtree: true, attributes: true });

    vidBtn.onclick = function (e) {
      e.preventDefault();
      var prompt = (document.getElementById('vid-prompt') || document.getElementById('prompt') || {}).value || '';
      var dur = getDuration('vid');
      var vidRefs = refUrls(videoSlots());
      if (vidRefs.files) {
        showError('vid', 'Spicy can only use references from your library or a link right now. Swap the uploaded photo for a library pick.');
        return;
      }
      if (!vidRefs.urls.length) {
        showError('vid', 'Add a reference image to make a spicy video.');
        return;
      }

      var label = vidBtn.textContent;
      lockPair(vidBtn, vidRegBtn);
      showProgress('vid');

      var vidExtras = { prompt: prompt, duration_seconds: dur, image_urls: vidRefs.urls };

      postSpicy('video_spicy', vidExtras).then(function (res) {
        if (!res.ok) {
          hideProgress('vid');
          showError('vid', friendlyError(res.data.error));
          unlockPair(vidBtn, vidRegBtn, label);
          return;
        }
        if (res.data.task_id) {
          paintProgress('vid', 15, 'Accepted — rendering video…');
          pollSpicyTask(res.data.task_id, 'vid', function () {
            setTimeout(function () { hideProgress('vid'); }, 3000);
            unlockPair(vidBtn, vidRegBtn, label);
            updateSpicyVidLabel();
            window.open('https://pornvault.si', '_blank');
          }, function (errMsg) {
            showError('vid', errMsg);
            setTimeout(function () { hideProgress('vid'); }, 2000);
            unlockPair(vidBtn, vidRegBtn, label);
            updateSpicyVidLabel();
          });
        } else {
          hideProgress('vid');
          showError('vid', friendlyError(res.data.error || 'No task ID returned'));
          unlockPair(vidBtn, vidRegBtn, label);
        }
      }).catch(function () {
        hideProgress('vid');
        showError('vid', 'Network error — check your connection and try again.');
        unlockPair(vidBtn, vidRegBtn, label);
        updateSpicyVidLabel();
      });
    };
  }

  // ── Extend: Spicy Extend ───────────────────────────────────
  var extBtn = document.getElementById('extend-mature-btn');
  var extRegBtn = document.getElementById('extend-btn');
  if (extBtn) {
    updateSpicyExtLabel();

    var extDurEl = document.getElementById('extend-duration');
    if (extDurEl) extDurEl.addEventListener('change', updateSpicyExtLabel);

    extBtn.onclick = function (e) {
      e.preventDefault();
      var prompt = (document.getElementById('extend-prompt') || document.getElementById('prompt') || {}).value || '';
      var dur = getDuration('extend');
      var vidUrl = '';
      var vidEl = document.getElementById('extend-preview-video') || document.querySelector('#extend-preview video');
      if (vidEl && vidEl.src) vidUrl = vidEl.src;
      if (!vidUrl && vidEl) { var srcTag = vidEl.querySelector && vidEl.querySelector('source'); if (srcTag) vidUrl = srcTag.src || ''; }
      if (!vidUrl) vidUrl = (document.getElementById('extend-video-url') || {}).value || '';
      if (!vidUrl) {
        showError('ext', 'Load a video first before extending.');
        return;
      }

      var label = extBtn.textContent;
      lockPair(extBtn, extRegBtn);
      showProgress('ext');

      postSpicy('extend_spicy', { prompt: prompt, duration_seconds: dur, video_url: vidUrl }).then(function (res) {
        if (!res.ok) {
          hideProgress('ext');
          showError('ext', friendlyError(res.data.error));
          unlockPair(extBtn, extRegBtn, label);
          return;
        }
        if (res.data.task_id) {
          paintProgress('ext', 15, 'Accepted — extending video…');
          pollSpicyTask(res.data.task_id, 'ext', function () {
            setTimeout(function () { hideProgress('ext'); }, 3000);
            unlockPair(extBtn, extRegBtn, label);
            updateSpicyExtLabel();
            window.open('https://pornvault.si', '_blank');
          }, function (errMsg) {
            showError('ext', errMsg);
            setTimeout(function () { hideProgress('ext'); }, 2000);
            unlockPair(extBtn, extRegBtn, label);
            updateSpicyExtLabel();
          });
        } else {
          hideProgress('ext');
          showError('ext', friendlyError(res.data.error || 'No task ID returned'));
          unlockPair(extBtn, extRegBtn, label);
        }
      }).catch(function () {
        hideProgress('ext');
        showError('ext', 'Network error — check your connection and try again.');
        unlockPair(extBtn, extRegBtn, label);
        updateSpicyExtLabel();
      });
    };
  }

  // ── Lock spicy buttons when regular generate is running ─────
  function wrapRegularBtn(regBtn, spicyBtn) {
    if (!regBtn || !spicyBtn) return;
    regBtn.addEventListener('click', function () {
      if (regBtn.disabled) return;
      spicyBtn.disabled = true;
      var check = setInterval(function () {
        if (!regBtn.disabled) {
          spicyBtn.disabled = false;
          clearInterval(check);
        }
      }, 500);
      setTimeout(function () { spicyBtn.disabled = false; clearInterval(check); }, 600000);
    });
  }
  wrapRegularBtn(imgRegBtn, imgBtn);
  wrapRegularBtn(vidRegBtn, vidBtn);
  wrapRegularBtn(extRegBtn, extBtn);
})();
