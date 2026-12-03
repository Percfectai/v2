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
  function fixGroup(id) {
    var el = $(id);
    if (!el) return;
    var chips = Array.prototype.slice.call(el.querySelectorAll('.style-chip'));
    var active = el.querySelector('.style-chip.active');
    if (active && !hidden(active)) return;
    var shown = chips.filter(function (c) { return !hidden(c); });
    var pick = shown[shown.length - 1] || shown[0];
    if (pick) pick.click();
  }

  function apply(mode) {
    var spicy = mode === 'spicy';
    document.body.classList.toggle('spicy-mode', spicy);
    Array.prototype.forEach.call(document.querySelectorAll('.pf-mode-seg button'), function (b) {
      b.setAttribute('aria-pressed', String(b.getAttribute('data-mode') === mode));
    });
    if (!spicy) ['vid-duration-chips', 'vid-res-chips', 'extend-chips', 'ext-res-chips'].forEach(fixGroup);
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
