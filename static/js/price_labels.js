// Live prices on every Generate button (Photos + Videos, regular + spicy).
// The numbers come from /api/price, which uses the same functions the server
// charges with, so the label is always what the click will cost.
(function () {
  'use strict';
  var timer = null, seq = 0;

  function slots(name) { try { return name === 'photo' ? photoRefs : videoRefs; } catch (e) { return []; } }
  function counts(arr) {
    var all = 0, urls = 0;
    (arr || []).forEach(function (r) {
      if (!r) return;
      all++;
      if (r.url || (r.preview && /^https?:/.test(String(r.preview)))) urls++;
    });
    return { all: all, urls: urls };
  }
  function num(v, d) { var n = parseInt(v, 10); return isNaN(n) ? d : n; }
  function fmt(n) { return Number(n).toLocaleString() + ' credit' + (Number(n) === 1 ? '' : 's'); }
  function setText(id, text) { var el = document.getElementById(id); if (el) el.textContent = text; }
  // Spicy buttons show a price only once there is a prompt to price (extend's prompt is optional).
  function hasPrompt(id) {
    var el = document.getElementById(id);
    return !!(el && String(el.value || '').trim());
  }
  function setBtn(id, base, credits, show) {
    var el = document.getElementById(id);
    if (!el || el.disabled) return;
    el.textContent = show ? base + ' (' + fmt(credits) + ')' : base;
  }

  // Regular Generate limits. Messages never name a provider.
  var REG_MAX_SECS = 15, REG_MAX_EXT = 10;
  function limitNote(afterId, noteId, msg) {
    var btn = document.getElementById(afterId);
    if (!btn) return;
    var note = document.getElementById(noteId);
    if (!note) {
      note = document.createElement('p');
      note.id = noteId;
      note.className = 'credit-note';
      note.style.cssText = 'text-align:center;margin:.3rem 0 0;color:#f6b26b;font-size:.78rem;';
      btn.parentNode.insertBefore(note, btn.nextSibling);
    }
    note.textContent = msg || '';
    note.style.display = msg ? 'block' : 'none';
    if (msg) { btn.disabled = true; btn.dataset.limitLocked = '1'; }
    else if (btn.dataset.limitLocked) { btn.disabled = false; delete btn.dataset.limitLocked; }
  }

  // Plain-language notes when a setting is adjusted for the model that will run.
  function spicyNote(afterId, noteId, notes) {
    var btn = document.getElementById(afterId);
    if (!btn) return;
    var note = document.getElementById(noteId);
    if (!note) {
      note = document.createElement('p');
      note.id = noteId;
      note.className = 'credit-note';
      note.style.cssText = 'text-align:center;margin:.3rem 0 0;color:#f6b26b;font-size:.78rem;';
      btn.parentNode.insertBefore(note, btn.nextSibling);
    }
    var text = (notes || []).join(' ');
    note.textContent = text;
    note.style.display = text ? 'block' : 'none';
  }

  function apply(p) {
    // Studios cost row (studios_v3.js) reads the latest server price from here.
    if (window.PercfectPrices) window.PercfectPrices.last = p;
    try { document.dispatchEvent(new CustomEvent('pf:price', { detail: p })); } catch (e) {}
    var res = p.resolution || '480p';
    if (window.PF_PHOTO_MODELS) window.PF_PHOTO_MODELS.update(p);
    if (window.PF_VIDEO_MODELS) window.PF_VIDEO_MODELS.update(p);
    var dur = num(window._duration, 6);
    var ext = num(window._extendSec, 6);
    // The price sits next to the button's words, and only once there is a prompt to price
    // (Extend's prompt is optional, so it always shows).
    var ip = hasPrompt('img-prompt'), vp = hasPrompt('vid-prompt');
    function tag(n) { return ' (' + fmt(n) + ')'; }
    setText('img-cost-label', ip ? tag(p.image) : '');
    setText('vid-cost-label', vp ? tag(p.video) : '');
    setText('vid-cost', String(p.video));
    setText('extend-cost', String(p.extend));
    setText('extend-cost-label', tag(p.extend));
    setBtn('img-mature-btn', 'Spicy Generate', p.image_spicy, ip);
    setBtn('vid-mature-btn', 'Spicy Generate', p.video_spicy, vp);
    setBtn('extend-mature-btn', 'Spicy Extend', p.extend_spicy, true);
    var vmsg = '';
    if (dur > REG_MAX_SECS) vmsg = 'Regular Generate goes up to ' + REG_MAX_SECS + ' seconds. Use Spicy Generate for longer videos.';
    else if (res === '1080p') vmsg = 'Regular Generate goes up to 720p. Use Spicy Generate for 1080p.';
    limitNote('vid-btn', 'vid-limit-note', vmsg);
    limitNote('extend-btn', 'ext-limit-note', ext > REG_MAX_EXT
      ? 'Regular Extend goes up to ' + REG_MAX_EXT + ' seconds. Use Spicy Extend for longer extends.' : '');
    spicyNote('vid-mature-btn', 'vid-spicy-note', p.video_spicy_notes);
    spicyNote('extend-mature-btn', 'ext-spicy-note', p.extend_spicy_notes);
    spicyNote('img-mature-btn', 'img-spicy-note', p.image_spicy_notes);
    var note = document.getElementById('duration-note');
    if (note) note.textContent = dur + 's · ' + res;
    var en = document.getElementById('extend-rate-note');
    if (en && en.parentNode) en.parentNode.textContent = '+' + ext + 's · ' + res;
  }

  function refresh() {
    clearTimeout(timer);
    timer = setTimeout(function () {
      var my = ++seq;
      var ph = counts(slots('photo')), vd = counts(slots('video'));
      var dur = num(window._duration, 6);
      var ext = num(window._extendSec, 6);
      var q = 'img_refs=' + ph.all + '&img_url_refs=' + ph.all +
        '&vid_refs=' + vd.all + '&vid_url_refs=' + vd.all +
        '&duration=' + dur + '&ext_duration=' + ext +
        '&resolution=' + encodeURIComponent(window._vidRes || '480p') +
        '&photo_model=' + encodeURIComponent(window._photoModel || '') +
        '&tier_id=' + encodeURIComponent(window._videoTier || '');
      fetch('/api/price?' + q, { credentials: 'same-origin' })
        .then(function (r) { return r.json(); })
        .then(function (p) { if (my === seq && p && p.ok) apply(p); })
        .catch(function () {});
    }, 120);
  }

  window._vidRes = window._vidRes || '480p';
  window.setVidRes = function (chip, res) {
    window._vidRes = ['480p', '720p', '1080p'].indexOf(res) >= 0 ? res : '480p';
    document.querySelectorAll('.res-chips .style-chip').forEach(function (c) {
      c.classList.toggle('active', c.getAttribute('data-res') === window._vidRes);
    });
    refresh();
  };
  window._vidAspect = window._vidAspect || '16:9';
  window.setVidAspect = function (chip, a) {
    window._vidAspect = ['16:9', '9:16', '1:1', '4:3', '3:4', '21:9'].indexOf(a) >= 0 ? a : '16:9';
    document.querySelectorAll('.aspect-chips .style-chip').forEach(function (c) {
      c.classList.toggle('active', c.getAttribute('data-aspect') === window._vidAspect);
    });
  };
  window.PercfectPrices = { refresh: refresh };

  function watch(id) {
    var el = document.getElementById(id);
    if (el) new MutationObserver(refresh).observe(el, { childList: true, subtree: true, attributes: true });
  }
  function init() {
    watch('img-ref-slots'); watch('vid-ref-slots');
    ['img-prompt', 'vid-prompt', 'extend-prompt'].forEach(function (id) {
      var el = document.getElementById(id);
      if (el) { el.addEventListener('input', refresh); el.addEventListener('change', refresh); }
    });
    ['vid-duration-chips', 'extend-chips'].forEach(function (id) {
      var el = document.getElementById(id);
      if (el) el.addEventListener('click', function () { setTimeout(refresh, 0); });
    });
    refresh();
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
  else init();
})();
