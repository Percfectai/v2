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
    try { vs = parseInt(window._duration, 10) || 6; } catch (e) {}
    try { es = parseInt(window._extendSec, 10) || 6; } catch (e) {}
    return { img: count('photo'), vid: count('video'), vs: vs, es: es };
  }
  var NEEDS = {
    imgShape: function (s) { return s.img !== 1; },
    imgSize: function (s) { return s.img >= 2; },
    imgSeed: function (s) { return s.img < 2; },
    imgExpand: function (s) { return s.img === 0; },
    vidShape: function (s) { return s.vid >= 2; },
    vid1080: function (s) { return !(s.vid >= 2 && s.vs <= 15); },
    vidSeed: function (s) { return s.vid < 2; },
    vidSound: function (s) { return s.vid < 2 && s.vs > 20; },
    // Look (Tuned / Original) is an LTX setting: any length when an LTX model is picked, else 16 to 20 seconds.
    vidLook: function (s) { return s.vid < 2 && ((window.pfVideoTierHasLook && window.pfVideoTierHasLook()) || (s.vs > 15 && s.vs <= 20)); },
    vidClosing: function (s) { return s.vid < 2 && !(s.vs > 15 && s.vs <= 20); },
    vidAudio: function (s) { return s.vid >= 2; },
    extClosing: function (s) { return !(s.es > 15 && s.es <= 20); },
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
      if (el.hasAttribute('data-nowhy')) { if (off && el.classList.contains('active')) { var alt = el.parentNode.querySelector('[data-res="720p"]'); if (alt) alt.click(); } return; }
      if (off && !w) { w = document.createElement('small'); w.className = 'pf-why'; el.parentNode.insertBefore(w, el.nextSibling); }
      if (w) { w.textContent = off ? (el.getAttribute('data-why') || '') : ''; w.style.display = off ? '' : 'none'; }
    });
  }

  // ── End frame (closing picture) and sound clips ─────────────
  // Pictures come from the library or this computer; sound clips from this computer.
  // Files are saved privately and Spicy gets a link that stops working after a few hours.
  var FRESH_MS = 5 * 3600 * 1000;
  var closing = { vid: null, ext: null }, clips = [], pendingFrame = null;
  function say(msg) {
    var el = $('spicyToast');
    if (!el) { el = document.createElement('div'); el.id = 'spicyToast'; document.body.appendChild(el); }
    el.textContent = msg; el.className = 'bad'; el.style.display = 'block';
    clearTimeout(say._t); say._t = setTimeout(function () { el.style.display = 'none'; }, 4200);
  }
  function absUrl(u) { try { return new URL(u, location.href).href; } catch (e) { return ''; } }
  function sendFile(file, kind) {
    var fd = new FormData(); fd.append('kind', kind); fd.append('file', file);
    return fetch('/api/spicy/upload-ref', { method: 'POST', body: fd, credentials: 'same-origin' })
      .then(function (r) { return r.json().catch(function () { return {}; }); })
      .then(function (d) { if (!d.ok) throw new Error(d.error || 'Couldn\'t save that. Please try again.'); return d.url; });
  }
  window.pfUpload = sendFile;
  function paintFrame(sect) {
    var box = document.querySelector('.pf-frame[data-frame="' + sect + '"]');
    if (!box) return;
    var c = closing[sect];
    box.querySelector('.pf-frame-box').style.backgroundImage = c ? 'url("' + c.url.replace(/"/g, '%22') + '")' : '';
    box.querySelector('.pf-frame-x').hidden = !c;
  }
  function setFrame(sect, url) {
    url = absUrl(url);
    if (url.indexOf('https://') !== 0) { say('That picture can\'t be used as an end frame.'); return; }
    closing[sect] = { url: url, t: Date.now() }; paintFrame(sect);
  }
  function paintClips() {
    var list = document.querySelector('.pf-audio-list'); if (!list) return;
    list.innerHTML = '';
    clips.forEach(function (c, i) {
      var chip = document.createElement('span'); chip.className = 'pf-clip';
      chip.textContent = (c.name || 'clip').slice(0, 14) + ' · ' + c.secs + 's ';
      var x = document.createElement('button'); x.type = 'button'; x.textContent = '×'; x.setAttribute('aria-label', 'Remove clip');
      x.onclick = function () { clips.splice(i, 1); paintClips(); };
      chip.appendChild(x); list.appendChild(chip);
    });
    var add = document.querySelector('.pf-audio-add'); if (add) add.hidden = clips.length >= 3;
  }
  function clipLength(file) {
    return new Promise(function (resolve, reject) {
      var a = new Audio(), u = URL.createObjectURL(file);
      a.preload = 'metadata';
      a.onloadedmetadata = function () { URL.revokeObjectURL(u); resolve(a.duration); };
      a.onerror = function () { URL.revokeObjectURL(u); reject(new Error('That clip couldn\'t be read. Use an MP3 or WAV file.')); };
      a.src = u;
    });
  }
  document.addEventListener('click', function (e) {
    var el = e.target.closest && e.target.closest('.pf-frame-lib, .pf-frame-up, .pf-frame-x, .pf-audio-add');
    if (!el || el.closest('.pf-need.pf-off')) return;
    var frame = el.closest('.pf-frame'), sect = frame && frame.getAttribute('data-frame');
    if (el.classList.contains('pf-frame-x')) { closing[sect] = null; paintFrame(sect); return; }
    if (el.classList.contains('pf-frame-up')) { frame.querySelector('input[type=file]').click(); return; }
    if (el.classList.contains('pf-audio-add')) { el.parentNode.querySelector('input[type=file]').click(); return; }
    if (el.classList.contains('pf-frame-lib')) {
      pendingFrame = sect;
      if (!window.__pfWrapped && typeof window.applyLibraryVideoImage === 'function') {
        window.__pfWrapped = true;
        var orig = window.applyLibraryVideoImage;
        window.applyLibraryVideoImage = function (p, slot) {
          if (pendingFrame) {
            var s2 = pendingFrame; pendingFrame = null;
            var u = p && (p.url || p.thumb || p.primary_image_url);
            if (u) setFrame(s2, u); else say('No picture on that library item.');
            return Promise.resolve(0);
          }
          return orig.apply(this, arguments);
        };
      }
      try { openStudioVideoImagePicker(); } catch (err) { pendingFrame = null; say('Your library isn\'t loaded. Refresh the page.'); }
    }
  });
  document.addEventListener('change', function (e) {
    var inp = e.target; if (!inp || inp.type !== 'file') return;
    var file = inp.files && inp.files[0];
    var frame = inp.closest && inp.closest('.pf-frame'), audio = inp.closest && inp.closest('.pf-audio');
    if (!file || (!frame && !audio)) return;
    inp.value = '';
    if (frame) {
      var sect = frame.getAttribute('data-frame');
      sendFile(file, 'image').then(function (u) { setFrame(sect, u); }).catch(function (err) { say(err.message); });
      return;
    }
    if (clips.length >= 3) { say('Up to 3 sound clips.'); return; }
    clipLength(file).then(function (d) {
      var secs = Math.ceil(d), total = clips.reduce(function (n, c) { return n + c.secs; }, 0);
      if (d < 2 || d > 15) throw new Error('Each clip must be 2 to 15 seconds long.');
      if (total + secs > 15) throw new Error('Sound clips can add up to 15 seconds in all.');
      return sendFile(file, 'audio').then(function (u) { clips.push({ url: u, name: file.name.replace(/\.[^.]+$/, ''), secs: secs, t: Date.now() }); paintClips(); });
    }).catch(function (err) { say(err.message); });
  });
  function fresh(o) { return o && Date.now() - o.t < FRESH_MS; }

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
    var need = function (n) { var el = root.querySelector('.pf-need[data-need="' + n + '"]'); return el && !el.classList.contains('pf-off'); };
    if ((section === 'vid' || section === 'ext') && need(section + 'Closing') && fresh(closing[section])) out.last_image_url = closing[section].url;
    if (section === 'vid' && need('vidAudio')) {
      var live = clips.filter(fresh); if (live.length) out.reference_audio_urls = live.map(function (c) { return c.url; });
    }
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
  // What the number of photos means, said in words, and a short pink pulse on the settings that just changed.
  var lastBucket = { img: null, vid: null };
  function bucket(n) { return n >= 2 ? 2 : n; }
  function words(sect, n) {
    if (sect === 'img') return n === 0 ? 'Words only: a brand-new picture.' : n === 1 ? 'One photo: your picture, edited. It keeps its shape.' : n + ' photos: blended together. Pick the shape and size you want.';
    return n === 0 ? 'Add a photo to start your video.' : n === 1 ? 'One photo: the video keeps your photo\'s shape.' : n + ' photos: they become your cast. Say in your prompt what each one is for. Pick the shape, and add sound clips.';
  }
  function notes() {
    var s = state();
    [['img', s.img, 'pf-ref-note-img', 'photo-advanced'], ['vid', s.vid, 'pf-ref-note-vid', 'vid-prompt-col']].forEach(function (r) {
      var el = $(r[2]); if (el) el.textContent = words(r[0], r[1]);
      var b = bucket(r[1]);
      if (lastBucket[r[0]] !== null && lastBucket[r[0]] !== b && document.body.classList.contains('spicy-mode')) {
        var col = $(r[3]); if (col) { col.classList.remove('pf-flash'); void col.offsetWidth; col.classList.add('pf-flash'); }
      }
      lastBucket[r[0]] = b;
    });
  }
  var tick = function () { refreshNeeds(); notes(); };
  var pending = null;
  function soon() { if (pending) return; pending = setTimeout(function () { pending = null; tick(); }, 0); }
  function watchAll() {
    ['img-ref-slots', 'vid-ref-slots', 'vid-duration-chips', 'extend-chips'].forEach(function (id) {
      var el = $(id); if (el) new MutationObserver(soon).observe(el, { childList: true, subtree: true, attributes: true, attributeFilter: ['class'] });
    });
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', watchAll); else watchAll();
  setInterval(tick, 800);

  // ── Spicy layout on Videos: prompt · references (middle) · settings (right), like Photos ──
  // Normal keeps its own layout (video screen in the middle). The settings are moved, not copied,
  // so every control keeps working and goes back where it was when switching to Normal.
  var moved = null;
  function bundle(n) { var w = n.nextElementSibling; return w && w.classList.contains('pf-why') ? [n, w] : [n]; }
  function layoutVideos(spicy) {
    var adv = $('vid-adv-col'); if (!adv) return;
    if (!moved) {
      moved = [];
      [['Length', $('vid-duration-chips')], ['Shape', $('vid-aspect-chips')], ['Resolution', $('vid-res-chips')],
       ['', document.querySelector('.pf-extra[data-sect="vid"]')], ['', $('duration-note')]].forEach(function (x) {
        if (!x[1]) return;
        var marker = document.createComment('pf'); x[1].parentNode.insertBefore(marker, x[1]);
        moved.push({ label: x[0], node: x[1], marker: marker });
      });
    }
    if (spicy) {
      adv.innerHTML = '';
      moved.forEach(function (m) {
        if (m.label) { var l = document.createElement('div'); l.className = 'photos-adv-label'; l.textContent = m.label; adv.appendChild(l); }
        bundle(m.node).forEach(function (n) { adv.appendChild(n); });
      });
    } else {
      moved.forEach(function (m) {
        var parts = bundle(m.node), at = m.marker;
        parts.forEach(function (n) { at.parentNode.insertBefore(n, at.nextSibling); at = n; });
      });
      adv.innerHTML = '';
    }
  }
  function vaultNotes() {
    var v = window.PF_VAULT || { name: 'pornvault.si', url: 'https://pornvault.si' };
    var here = v.here || String(location.hostname || '').toLowerCase().replace(/^www\./, '') === 'pornvault.si';
    if (here) {
      // Already on the vault: creations land in this site's Library, nothing to go to.
      ['pf-vault-img', 'pf-vault-vid'].forEach(function (id) { var el = $(id); if (el && !el.firstChild) el.innerHTML = '<b>Private by design.</b> Your creations are saved to your <a href="/library/">Library</a> on this site.'; });
      var ext0 = $('pf-vault-ext');
      if (ext0 && !ext0.firstChild) ext0.innerHTML = '<b>Extending a Spicy creation?</b> Open it in your <a href="/library/">Library</a> and press Extend there.';
      return;
    }
    var html = '<b>Private by design.</b> Spicy creations never show on this site. They are kept on ' +
      '<a href="' + v.url + '" target="_blank" rel="noopener">' + v.name + '</a> and open with your same PercfectAI username and password, ' +
      'so your personal content stays completely private.';
    ['pf-vault-img', 'pf-vault-vid'].forEach(function (id) { var el = $(id); if (el && !el.firstChild) el.innerHTML = html; });
    var ext = $('pf-vault-ext');
    if (ext && !ext.firstChild) ext.innerHTML = '<b>Extending a Spicy creation?</b> Open it in <a href="' + v.url + '" target="_blank" rel="noopener">' + v.name +
      '</a> and press Extend there. Your PercfectAI credits are checked and held first. A video from your computer or library works here too.';
  }

  function apply(mode) {
    var spicy = mode === 'spicy';
    document.body.classList.toggle('spicy-mode', spicy);
    layoutVideos(spicy);
    vaultNotes();
    Array.prototype.forEach.call(document.querySelectorAll('.pf-mode-seg button'), function (b) {
      b.setAttribute('aria-pressed', String(b.getAttribute('data-mode') === mode));
    });
    if (!spicy) ['vid-duration-chips', 'vid-res-chips', 'extend-chips', 'ext-res-chips'].forEach(function (g) { fixGroup(g); });
    if (!spicy) fixGroup('vid-aspect-chips', true);
    if (window.pfSyncDuration) window.pfSyncDuration();
    tick();
    // Photo slots: Normal allows 3, Spicy 4. The extra slot is crossed out, and emptied if switching back.
    window.photoLimit = spicy ? (window.pfPhotoMaxRefs ? window.pfPhotoMaxRefs() : 4) : 3;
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
