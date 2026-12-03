// Normal | Spicy switch for Photos and Videos.
// The switch only sets a body class. CSS (spicy_mode.css) shows each mode's own
// buttons and settings; this file keeps the choice and makes sure no hidden setting stays selected.
(function () {
  'use strict';
  var KEY = 'pf_mode';

  function get() { try { return localStorage.getItem(KEY) === 'spicy' ? 'spicy' : 'normal'; } catch (e) { return 'normal'; } }
  function save(m) { try { localStorage.setItem(KEY, m); } catch (e) {} }
  function $(id) { return document.getElementById(id); }
  function hidden(el) { return el.offsetParent === null; }

  // If the chip that was selected is gone in this mode, pick the nearest one still showing.
  function fixGroup(id, first) {
    var el = $(id);
    if (!el) return;
    var chips = Array.prototype.slice.call(el.querySelectorAll('.style-chip'));
    var active = el.querySelector('.style-chip.active');
    if (active && !hidden(active)) return;
    var shown = chips.filter(function (c) { return !hidden(c); });
    var pick = first ? shown[0] : (shown[shown.length - 1] || shown[0]);
    if (pick) pick.click();
  }

  // ── Settings a Spicy creation can use right now ─────────────
  // The picture/video model is chosen from the photos and the length, so some settings only
  // exist for some choices. The ones that don't apply are crossed out, with the reason.
  function count(name) { try { return (name === 'photo' ? photoRefs : videoRefs).filter(Boolean).length; } catch (e) { return 0; } }
  function num(name, d) { try { return parseInt(window[name] !== undefined ? window[name] : eval(name), 10) || d; } catch (e) { return d; } }
  function state() {
    var vs = 6, es = 6;
    try { vs = parseInt(_duration, 10) || 6; } catch (e) {}
    try { es = parseInt(_extendSec, 10) || 6; } catch (e) {}
    return { img: count('photo'), vid: count('video'), vs: vs, es: es };
  }
  var NEEDS = {
    imgShape: function (s) { return s.img !== 1; },
    imgSize: function (s) { return s.img >= 2; },
    imgSeed: function (s) { return s.img < 2; },
    imgExpand: function (s) { return s.img === 0; },
    vidShape: function (s) { return s.vid >= 2; },
    vidSeed: function (s) { return s.vid < 2; },
    vidSound: function (s) { return s.vid < 2 && s.vs > 20; },
    vidLook: function (s) { return s.vid < 2 && s.vs > 15 && s.vs <= 20; },
    extSeed: function () { return true; },
    extSound: function (s) { return s.es > 20; },
    extLook: function (s) { return s.es > 15 && s.es <= 20; }
  };
  function refreshNeeds() {
    var spicy = document.body.classList.contains('spicy-mode'), s = state();
    Array.prototype.forEach.call(document.querySelectorAll('.pf-need'), function (el) {
      var fn = NEEDS[el.getAttribute('data-need')];
      var off = spicy && fn ? !fn(s) : false;
      el.classList.toggle('pf-off', off);
      Array.prototype.forEach.call(el.querySelectorAll('input,button'), function (i) { i.disabled = off; });
      var w = el.nextElementSibling && el.nextElementSibling.classList.contains('pf-why') ? el.nextElementSibling : null;
      if (off && !w) { w = document.createElement('small'); w.className = 'pf-why'; el.parentNode.insertBefore(w, el.nextSibling); }
      if (w) { w.textContent = off ? (el.getAttribute('data-why') || '') : ''; w.style.display = off ? '' : 'none'; }
    });
  }
  // The values the Spicy buttons send along with a creation (only settings that apply).
  window.pfSpicyOpts = function (section) {
    var root = { img: $('img-panel'), vid: $('vid-panel'), ext: $('vid-extend') }[section];
    var out = {};
    if (!root) return out;
    Array.prototype.forEach.call(root.querySelectorAll('.pf-spicy-only [data-opt], .pf-spicy-only.pf-opt[data-opt]'), function (el) {
      if (el.closest('.pf-need.pf-off')) return;
      var k = el.getAttribute('data-opt');
      if (el.tagName === 'INPUT' && el.type === 'checkbox') { if (el.checked) out[k] = true; }
      else if (el.tagName === 'INPUT') { if (el.value !== '' && parseInt(el.value, 10) > 0) out[k] = parseInt(el.value, 10); }
      else { var a = el.querySelector('.style-chip.active'); if (a) out[k] = a.getAttribute('data-val'); }
    });
    return out;
  };
  document.addEventListener('click', function (e) {
    var chip = e.target.closest && e.target.closest('.pf-opt .style-chip');
    if (chip && !chip.closest('.pf-need.pf-off')) {
      Array.prototype.forEach.call(chip.parentNode.querySelectorAll('.style-chip'), function (c) { c.classList.toggle('active', c === chip); });
      return;
    }
    var dice = e.target.closest && e.target.closest('.pf-dice');
    if (dice) { var inp = dice.parentNode.querySelector('.pf-seed'); if (inp) inp.value = String(1 + Math.floor(Math.random() * 2147483646)); }
  });
  setInterval(refreshNeeds, 600);

  function apply(mode) {
    var spicy = mode === 'spicy';
    document.body.classList.toggle('spicy-mode', spicy);
    Array.prototype.forEach.call(document.querySelectorAll('.pf-mode-seg button'), function (b) {
      b.setAttribute('aria-pressed', String(b.getAttribute('data-mode') === mode));
    });
    if (!spicy) ['vid-duration-chips', 'vid-res-chips', 'extend-chips', 'ext-res-chips'].forEach(function (g) { fixGroup(g); });
    if (!spicy) fixGroup('vid-aspect-chips', true);
    refreshNeeds();
    // Photo slots: Normal allows 3, Spicy 4. The extra slot is crossed out, and emptied if switching back.
    window.photoLimit = spicy ? 4 : 3;
    try { if (!spicy && photoRefs[3]) photoRefs[3] = null; } catch (e) {}
    try { photoPaintSlots(); } catch (e) {}
    var onVideos = !!$('vid-panel');
    var note = $('pfModeNote');
    if (note) {
      if (onVideos) {
        note.textContent = spicy
          ? 'Spicy: videos up to 30 seconds, up to 1080p. Your creations go to your private vault.'
          : 'Normal: videos up to 15 seconds, up to 720p.';
      } else {
        note.textContent = spicy
          ? 'Spicy: up to 4 reference photos. Your creations go to your private vault.'
          : 'Normal: up to 3 reference photos.';
      }
    }
    if (window.PercfectPrices && window.PercfectPrices.refresh) window.PercfectPrices.refresh();
  }

  function build() {
    var hero = document.querySelector('.studio-hero .container');
    if (!hero || $('pfMode')) return;
    var wrap = document.createElement('div');
    wrap.id = 'pfMode';
    wrap.className = 'pf-mode';
    wrap.innerHTML = '<div class="pf-mode-seg" role="group" aria-label="Mode"><span class="pf-thumb"></span>' +
      '<button type="button" data-mode="normal" aria-pressed="true">Normal</button>' +
      '<button type="button" data-mode="spicy" aria-pressed="false">Spicy</button></div>';
    var note = document.createElement('div');
    note.id = 'pfModeNote'; note.className = 'pf-mode-note';
    hero.appendChild(wrap); hero.appendChild(note);
    wrap.addEventListener('click', function (e) {
      var b = e.target.closest('button[data-mode]');
      if (!b) return;
      save(b.getAttribute('data-mode')); apply(b.getAttribute('data-mode'));
    });
  }

  function start() { build(); apply(get()); }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start); else start();
})();
