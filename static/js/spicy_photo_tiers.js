/**
 * Spicy Photos: model tiers (Tier 1, Tier 2, ...). Each button shows the owner's short code (full name in the tooltip), its
 * price in dollars and its price in credits, and they change live with the number of photos.
 *
 * Nothing about the models is written here. The list, prices, photo limits and "needs a photo"
 * rules all come from /api/price (photo_models), which is built from spicy_photo_models.py,
 * the same code the server charges with. A new tier or model only needs a new entry there.
 *
 * Works on percfectai.com Photos and on the copy of the page on pornvault.si.
 * - The chosen id is window._photoModel; price_labels.js sends it as photo_model with every
 *   price request, and pfSpicyOpts (spicy_mode.js) sends it with the creation (data-opt).
 * - The number of photos allowed follows the model (window.photoLimit), so extra photos can't be added.
 */
(function (global) {
  'use strict';
  var KEY = 'pf_photo_model', DEF = 'sd45';
  var model = DEF, tiers = [], pending = '';

  try { model = localStorage.getItem(KEY) || DEF; } catch (e) {}
  global._photoModel = model;

  function $(id) { return document.getElementById(id); }
  function find(id) {
    for (var i = 0; i < tiers.length; i++) {
      for (var j = 0; j < tiers[i].models.length; j++) if (tiers[i].models[j].id === id) return tiers[i].models[j];
    }
    return null;
  }
  function creditsText(n) { return Number(n).toLocaleString() + ' credit' + (Number(n) === 1 ? '' : 's'); }

  // How many photos the picked model takes, capped by the 4 slots on the page.
  global.pfPhotoMaxRefs = function () {
    var m = find(model);
    return Math.max(1, Math.min(4, m ? m.max_refs : 4));
  };
  function applyLimit() {
    if (!document.body.classList.contains('spicy-mode')) return;
    var lim = global.pfPhotoMaxRefs();
    if (global.photoLimit === lim) return;
    global.photoLimit = lim;
    try { global.photoPaintSlots(); } catch (e) {}
  }

  function css() {
    if ($('pf-photo-tiers-css')) return;
    var s = document.createElement('style'); s.id = 'pf-photo-tiers-css';
    s.textContent =
      '#pf-photo-models .pf-pm-tier{margin:.15rem 0 .5rem}' +
      '#pf-photo-models .pf-pm-tier-label{font-size:.7rem;letter-spacing:.08em;text-transform:uppercase;opacity:.75;margin:.1rem 0 .15rem}' +
      '#pf-photo-models .pf-pm-chips{display:flex;flex-direction:column;gap:.35rem}' +
      '#pf-photo-models .pf-pm{display:flex;flex-direction:column;align-items:flex-start;gap:.1rem;width:100%;text-align:left;padding:.45rem .65rem;cursor:pointer}' +
      '#pf-photo-models .pf-pm-name{font-weight:700;font-size:.9rem;line-height:1.15}' +
      '#pf-photo-models .pf-pm-price{font-size:.78rem;opacity:.9;font-variant-numeric:tabular-nums}' +
      '#pf-photo-models .pf-pm-hint{font-size:.68rem;opacity:.8;line-height:1.25}' +
      '#pf-photo-models .pf-pm:disabled{opacity:.4;cursor:not-allowed}' +
      '#pf-photo-models .pf-pm.active{outline:2px solid #ff2d95;outline-offset:1px}';
    document.head.appendChild(s);
  }

  function inject() {
    if ($('pf-photo-models-wrap')) return true;
    var host = $('photo-advanced');
    if (!host) return false;
    css();
    var wrap = document.createElement('div');
    wrap.id = 'pf-photo-models-wrap';
    wrap.className = 'pf-spicy-only';
    wrap.innerHTML =
      '<div class="photos-adv-label">Model</div>' +
      '<div id="pf-photo-models" class="pf-opt" data-opt="photo_model" role="group" aria-label="Photo model"></div>' +
      '<p class="pf-fine" id="pf-photo-model-note" style="margin:.1rem 0 .5rem"></p>';
    host.insertBefore(wrap, host.firstChild);
    // Capture here so spicy_mode.js's generic chip handler never sees these clicks.
    $('pf-photo-models').addEventListener('click', function (e) {
      var b = e.target.closest && e.target.closest('.pf-pm');
      if (!b) return;
      e.stopPropagation();
      if (b.disabled) return;
      choose(b.getAttribute('data-val'));
    });
    return true;
  }

  function choose(id) {
    if (!find(id) || id === model) return;
    model = id; global._photoModel = id; pending = '';
    try { localStorage.setItem(KEY, id); } catch (e) {}
    paint();
    applyLimit();
    if (global.PercfectPrices) global.PercfectPrices.refresh();
  }

  function paint() {
    var root = $('pf-photo-models');
    if (!root) return;
    if (!tiers.length) { root.innerHTML = '<div class="pf-fine">Loading models…</div>'; return; }
    var html = '';
    tiers.forEach(function (t) {
      if (!t.models || !t.models.length) return;   // never show an empty tier
      html += '<div class="pf-pm-tier"><div class="pf-pm-tier-label">' + t.label + '</div><div class="pf-pm-chips">';
      t.models.forEach(function (m) {
        var on = m.id === model;
        html += '<button type="button" class="style-chip pf-pm' + (on ? ' active' : '') + '" data-val="' + m.id + '"' +
          (m.enabled ? '' : ' disabled') + ' title="' + (m.name + (m.hint ? ' · ' + m.hint : '')).replace(/"/g, '&quot;') + '"' +
          '>' +
          '<span class="pf-pm-name">' + (m.short || m.name) + '</span>' +
          '<span class="pf-pm-price">' + m.usd_text + ' · ' + creditsText(m.credits) + '</span>' +
          (m.enabled ? '' : '<span class="pf-pm-hint">' + m.hint + '</span>') +
          '</button>';
      });
      html += '</div></div>';
    });
    root.innerHTML = html;
    var note = $('pf-photo-model-note');
    if (note) {
      var m = find(model);
      note.textContent = pending || (m && m.via && m.via !== m.name ? 'With no photo, ' + m.via + ' makes the picture.' : '');
    }
  }

  // Called by price_labels.js with every /api/price answer.
  function update(p) {
    if (!p || !p.photo_models) return;
    tiers = p.photo_models;
    if (!inject()) return;
    var cur = find(model);
    if (!cur || !cur.enabled) {
      // The pick can't run with these photos (needs a photo / too many photos): go back to the default.
      // The pick isn't offered for this many photos: switch to the first one that is.
      pending = '';
      var first = (tiers[0] && tiers[0].models && tiers[0].models[0]) ? tiers[0].models[0].id : DEF;
      model = first; global._photoModel = first;
      try { localStorage.setItem(KEY, first); } catch (e) {}
      if (global.PercfectPrices) setTimeout(global.PercfectPrices.refresh, 0);
    }
    paint();
    applyLimit();
  }

  global.PF_PHOTO_MODELS = { update: update, choose: choose, get: function () { return model; } };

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
