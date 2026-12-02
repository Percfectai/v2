// Spicy button routing — photos, videos, extend
// Regular Generate and Spicy Generate of the same kind cannot run at the same time.
// Credits: spicy image = 10, spicy video/extend = 15/sec
(function () {
  'use strict';

  // ── Helpers ──────────────────────────────────────────────────
  function postSpicy(kind, extra) {
    var form = new FormData();
    form.set('kind', kind);
    if (extra) Object.keys(extra).forEach(function (k) { form.set(k, extra[k]); });
    return fetch('/percfectstudios/generate-spicy', {
      method: 'POST',
      body: form,
      credentials: 'same-origin',
    }).then(function (r) { return r.json().then(function (d) { return { ok: r.ok, data: d }; }); });
  }

  function showVault(data) {
    var url = 'https://pornvault.si';
    alert((data && data.message) || 'Sent to pornvault.si — sign in there with your same percfectai.com login to view it.');
    window.open(url, '_blank');
  }

  // Lock/unlock a pair: when one is running, disable the other
  function lockPair(active, other) {
    if (active) active.disabled = true;
    if (other) other.disabled = true;
  }
  function unlockPair(active, other, activeLabel) {
    if (active) { active.disabled = false; active.textContent = activeLabel; }
    if (other) other.disabled = false;
  }

  // ── Photos: Spicy Generate (10 credits) ─────────────────────
  var imgBtn = document.getElementById('img-mature-btn');
  var imgRegBtn = document.getElementById('img-btn');
  if (imgBtn) {
    imgBtn.textContent = 'Spicy Generate (10)';
    imgBtn.onclick = function (e) {
      e.preventDefault();
      var prompt = (document.getElementById('img-prompt') || document.getElementById('prompt') || {}).value || '';
      var imgUrl = '';
      var refEl = document.getElementById('img-ref-preview') || document.querySelector('.ref-preview img');
      if (refEl && refEl.src && !refEl.src.endsWith('#')) imgUrl = refEl.src;

      lockPair(imgBtn, imgRegBtn);
      imgBtn.textContent = 'Generating…';

      var extras = { prompt: prompt };
      if (imgUrl) extras.image_url = imgUrl;

      postSpicy('image_spicy', extras).then(function (res) {
        if (res.ok && res.data.task_id) showVault(res.data);
        else alert(res.data.error || 'Spicy photo failed');
      }).catch(function () { alert('Spicy photo failed'); }).finally(function () {
        unlockPair(imgBtn, imgRegBtn, 'Spicy Generate (10)');
      });
    };
  }

  // ── Videos: Spicy Generate (15/sec) ─────────────────────────
  var vidBtn = document.getElementById('vid-mature-btn');
  var vidRegBtn = document.getElementById('vid-btn');
  if (vidBtn) {
    vidBtn.textContent = 'Spicy Generate (15/s)';
    vidBtn.onclick = function (e) {
      e.preventDefault();
      var prompt = (document.getElementById('vid-prompt') || document.getElementById('prompt') || {}).value || '';
      var dur = (document.getElementById('vid-duration') || {}).value || '6';
      var vidImgUrl = '';
      var vidRefEl = document.getElementById('vid-ref-preview') || document.querySelector('.vid-ref-preview img');
      if (vidRefEl && vidRefEl.src && !vidRefEl.src.endsWith('#')) vidImgUrl = vidRefEl.src;

      lockPair(vidBtn, vidRegBtn);
      vidBtn.textContent = 'Generating…';

      var vidExtras = { prompt: prompt, duration_seconds: dur };
      if (vidImgUrl) vidExtras.image_url = vidImgUrl;

      postSpicy('video_spicy', vidExtras).then(function (res) {
        if (res.ok && res.data.task_id) showVault(res.data);
        else alert(res.data.error || 'Spicy video failed');
      }).catch(function () { alert('Spicy video failed'); }).finally(function () {
        unlockPair(vidBtn, vidRegBtn, 'Spicy Generate (15/s)');
      });
    };
  }

  // ── Extend: Spicy Generate (15/sec) ─────────────────────────
  var extBtn = document.getElementById('extend-mature-btn');
  var extRegBtn = document.getElementById('extend-btn');
  if (extBtn) {
    extBtn.textContent = 'Spicy Generate (15/s)';
    extBtn.onclick = function (e) {
      e.preventDefault();
      var prompt = (document.getElementById('extend-prompt') || document.getElementById('prompt') || {}).value || '';
      var dur = (document.getElementById('extend-duration') || {}).value || '6';
      // Find the source video to extend
      var vidUrl = '';
      var vidEl = document.getElementById('extend-preview-video') || document.querySelector('#extend-preview video');
      if (vidEl && vidEl.src) vidUrl = vidEl.src;
      if (!vidUrl && vidEl) { var srcTag = vidEl.querySelector && vidEl.querySelector('source'); if (srcTag) vidUrl = srcTag.src || ''; }
      if (!vidUrl) vidUrl = (document.getElementById('extend-video-url') || {}).value || '';
      if (!vidUrl) { alert('Load a video first before extending.'); return; }

      lockPair(extBtn, extRegBtn);
      extBtn.textContent = 'Generating…';

      postSpicy('extend_spicy', { prompt: prompt, duration_seconds: dur, video_url: vidUrl }).then(function (res) {
        if (res.ok && res.data.task_id) showVault(res.data);
        else alert(res.data.error || 'Spicy extend failed');
      }).catch(function () { alert('Spicy extend failed'); }).finally(function () {
        unlockPair(extBtn, extRegBtn, 'Spicy Generate (15/s)');
      });
    };
  }

  // Also lock spicy buttons when regular generate is running
  // The regular buttons use onclick handlers — we wrap them
  function wrapRegularBtn(regBtn, spicyBtn) {
    if (!regBtn || !spicyBtn) return;
    var origClick = regBtn.onclick;
    regBtn.addEventListener('click', function () {
      if (regBtn.disabled) return;
      spicyBtn.disabled = true;
      // Poll until the regular button re-enables (generation done)
      var check = setInterval(function () {
        if (!regBtn.disabled) {
          spicyBtn.disabled = false;
          clearInterval(check);
        }
      }, 500);
      // Safety: unlock after 10 min no matter what
      setTimeout(function () { spicyBtn.disabled = false; clearInterval(check); }, 600000);
    });
  }
  wrapRegularBtn(imgRegBtn, imgBtn);
  wrapRegularBtn(vidRegBtn, vidBtn);
  wrapRegularBtn(extRegBtn, extBtn);
})();
