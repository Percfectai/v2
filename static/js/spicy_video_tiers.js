/**
 * Spicy Videos: model tiers (Tier 1, Tier 2, Tier 3). Each button shows the owner's short code (full name in the tooltip), its price in
 * dollars and its price in credits for the length and resolution picked right now.
 *
 * Nothing about the models is written here. The list, prices, lengths and the default all come from
 * /api/price (video_models), built by spicy_video_models.py from studio_jobs_spicy.py: the same code the
 * server charges with. A new model only needs a new entry there.
 *
 * Works on percfectai.com Videos and on the copy of the page on pornvault.si.
 * - The chosen tier id is window._videoTier. price_labels.js sends it as tier_id with every price request,
 *   and pfSpicyOpts (spicy_mode.js) sends it with the creation (data-opt="tier_id").
 * - The first time (nothing saved), the server's default is used: LTX 2.3 Spicy LoRA.
 * - With 2 or more photos the server picks the video model itself, so the buttons can't be chosen.
 */
(function (global) {
  'use strict';
  var KEY = 'pf_video_tier';
  var model = '', tiers = [], deflt = '', multi = false, painted = '';

  try { model = localStorage.getItem(KEY) || ''; } catch (e) {}
  global._videoTier = model;   // '' = the server's default

  function $(id) { return document.getElementById(id); }
  function find(id) {
    for (var i = 0; i < tiers.length; i++) {
      for (var j = 0; j < tiers[i].models.length; j++) if (tiers[i].models[j].id === id) return tiers[i].models[j];
    }
    return null;
  }
  function creditsText(n) { return Number(n).toLocaleString() + ' credit' + (Number(n) === 1 ? '' : 's'); }
  function esc(s) { return String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/"/g, '&quot;'); }
  function current() { return model && find(model) ? model : deflt; }

  // Does the picked model use the Tuned / Original look (LTX models)? spicy_mode.js asks this.
  global.pfVideoTierHasLook = function () { return /^LTX/.test((find(current()) || {}).name || ''); };

  function css() {
    if ($('pf-video-tiers-css')) return;
    var s = document.createElement('style'); s.id = 'pf-video-tiers-css';
    s.textContent =
      '#pf-video-models .pf-pm-tier{margin:.15rem 0 .5rem}' +
      '#pf-video-models .pf-pm-tier-label{font-size:.7rem;letter-spacing:.08em;text-transform:uppercase;opacity:.75;margin:.1rem 0 .15rem}' +
      '#pf-video-models .pf-pm-chips{display:flex;flex-direction:column;gap:.35rem}' +
      '#pf-video-models .pf-pm{display:flex;flex-direction:column;align-items:flex-start;gap:.1rem;width:100%;text-align:left;padding:.45rem .65rem;cursor:pointer}' +
      '#pf-video-models .pf-pm-name{font-weight:700;font-size:.9rem;line-height:1.15}' +
      '#pf-video-models .pf-pm-price{font-size:.78rem;opacity:.9;font-variant-numeric:tabular-nums}' +
      '#pf-video-models .pf-pm-hint{font-size:.68rem;opacity:.8;line-height:1.25}' +
      '#pf-video-models .pf-pm:disabled{opacity:.4;cursor:not-allowed}' +
      '#pf-video-models .pf-pm.active{outline:2px solid #ff2d95;outline-offset:1px}';
    document.head.appendChild(s);
  }

  function inject() {
    if ($('pf-video-models-wrap')) return true;
    var panel = $('vid-panel');
    var anchor = panel && (panel.querySelector('.pf-extra[data-sect="vid"]') || $('vid-res-chips'));
    if (!anchor) return false;
    css();
    var wrap = document.createElement('div');
    wrap.id = 'pf-video-models-wrap';
    wrap.className = 'pf-spicy-only';
    wrap.innerHTML =
      '<div class="photos-adv-label" style="margin:.5rem 0 .2rem">Model</div>' +
      '<div id="pf-video-models" class="pf-opt" data-opt="tier_id" role="group" aria-label="Video model"></div>' +
      '<p class="pf-fine" id="pf-video-model-note" style="margin:.1rem 0 .5rem"></p>';
    if (anchor.classList && anchor.classList.contains('pf-extra')) anchor.parentNode.insertBefore(wrap, anchor);
    else anchor.parentNode.insertBefore(wrap, anchor.nextSibling);
    // Capture here so spicy_mode.js's generic chip handler never sees these clicks.
    $('pf-video-models').addEventListener('click', function (e) {
      var b = e.target.closest && e.target.closest('.pf-pm');
      if (!b) return;
      e.stopPropagation();
      if (b.disabled) return;
      choose(b.getAttribute('data-val'));
    });
    return true;
  }

  function choose(id) {
    if (!find(id) || id === current()) return;
    model = id; global._videoTier = id;
    try { localStorage.setItem(KEY, id); } catch (e) {}
    paint();
    if (global.PercfectPrices) global.PercfectPrices.refresh();
  }

  function paint() {
    var root = $('pf-video-models');
    if (!root) return;
    if (!tiers.length) { root.innerHTML = '<div class="pf-fine">Loading models…</div>'; return; }
    var cur = current(), html = '';
    tiers.forEach(function (t) {
      if (!t.models || !t.models.length) return;
      html += '<div class="pf-pm-tier"><div class="pf-pm-tier-label">' + esc(t.label) + '</div><div class="pf-pm-chips">';
      t.models.forEach(function (m) {
        var on = m.id === cur;
        html += '<button type="button" class="style-chip pf-pm' + (on ? ' active' : '') + '" data-val="' + esc(m.id) + '"' +
          (m.enabled ? '' : ' disabled') + ' title="' + esc(m.name + (m.note ? ' · ' + m.note : '')) + '"' +
          '>' +
          '<span class="pf-pm-name">' + esc(m.short || m.name) + '</span>' +
          '<span class="pf-pm-price">' + esc(m.usd_text) + ' · ' + creditsText(m.credits) + '</span>' +
          '</button>';
      });
      html += '</div></div>';
    });
    var key = html + '|' + cur;
    if (key !== painted) { root.innerHTML = html; painted = key; }
    var note = $('pf-video-model-note'), m = find(cur);
    var range = (!multi && m && m.min_seconds && m.max_seconds) ? [m.min_seconds, m.max_seconds] : [3, 30];
    if (String(range) !== String(global.pfVidRange)) {
      global.pfVidRange = range;
      if (global.pfSyncDuration) global.pfSyncDuration();
    }
    if (note) {
      var bits = [];
      if (multi) bits.push('With 2 or more photos the video model is chosen for you.');
      else if (m) {
        if (m.note) bits.push(m.note);
        if (m.seconds && m.min_seconds && m.max_seconds && (m.seconds < global._duration || global._duration < m.min_seconds))
          bits.push('This model makes ' + m.seconds + ' seconds.');
      }
      note.textContent = bits.join(' ');
    }
  }

  // Called by price_labels.js with every /api/price answer.
  function update(p) {
    if (!p || !p.video_models) return;
    tiers = p.video_models.tiers || [];
    deflt = p.video_models.default || '';
    multi = !!p.video_models.multi_photo;
    if (!inject()) return;
    // A saved pick the server no longer offers: fall back to the default.
    if (model && !find(model)) { model = ''; global._videoTier = ''; try { localStorage.removeItem(KEY); } catch (e) {} }
    paint();
  }

  global.PF_VIDEO_MODELS = { update: update, choose: choose, get: current };

  function start() {
    inject();
    var tries = 0, t = setInterval(function () {
      inject();
      if (global.PercfectPrices) global.PercfectPrices.refresh();
      if (tiers.length || ++tries > 20) clearInterval(t);
    }, 500);
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start); else start();
})(typeof window !== 'undefined' ? window : this);
