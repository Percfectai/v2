/* Percfect Productions — CapCut-style editor that runs entirely in the browser.
 * Media bin (left) · big player (center) · clip settings (right) · timeline (bottom).
 * Timeline = ordered clips, each a window [in, out] of a media file at a speed.
 * Export draws the timeline to a canvas and records it (MediaRecorder): no server, no cost.
 */
(function () {
  'use strict';
  var $ = function (id) { return document.getElementById(id); };
  var uid = function () { return Math.random().toString(36).slice(2, 10); };

  // ── state ────────────────────────────────────────────────
  var media = [];               // {id, name, url, duration, thumb, remote}
  var clips = [];               // {id, mediaId, in, out, speed, volume}
  var sel = null;               // selected clip id
  var playhead = 0;             // seconds on the timeline
  var zoom = 60;                // pixels per second
  var playing = false;
  var aspect = '16:9', fit = 'cover';
  var undoStack = [], redoStack = [];
  var pv = $('pv');
  var cur = { idx: -1 };        // clip currently loaded in the player

  // ── helpers ──────────────────────────────────────────────
  function fmt(t) { t = Math.max(0, t || 0); var m = Math.floor(t / 60), s = t - m * 60; return m + ':' + (s < 10 ? '0' : '') + s.toFixed(1); }
  function mediaOf(c) { for (var i = 0; i < media.length; i++) if (media[i].id === c.mediaId) return media[i]; return null; }
  function len(c) { return (c.out - c.in) / (c.speed || 1); }
  function total() { return clips.reduce(function (a, c) { return a + len(c); }, 0); }
  function startOf(i) { var t = 0; for (var k = 0; k < i; k++) t += len(clips[k]); return t; }
  function clipAt(t) {
    var acc = 0;
    for (var i = 0; i < clips.length; i++) { var L = len(clips[i]); if (t < acc + L || i === clips.length - 1) return { idx: i, local: Math.min(Math.max(0, t - acc), L) }; acc += L; }
    return { idx: -1, local: 0 };
  }
  function toast(msg) { var el = $('toast'); el.textContent = msg; el.hidden = false; clearTimeout(toast._t); toast._t = setTimeout(function () { el.hidden = true; }, 2200); }
  function snapshot() { undoStack.push(JSON.stringify({ clips: clips, sel: sel })); if (undoStack.length > 80) undoStack.shift(); redoStack.length = 0; }
  function restore(json) { var s = JSON.parse(json); clips = s.clips; sel = s.sel; render(); seek(Math.min(playhead, total())); }

  // ── media bin ────────────────────────────────────────────
  function probe(url, remote) {
    return new Promise(function (resolve) {
      var v = document.createElement('video');
      v.preload = 'metadata'; v.muted = true; if (remote) v.crossOrigin = 'anonymous';
      v.onloadedmetadata = function () {
        var d = v.duration;
        v.currentTime = Math.min(1, d / 3);
        v.onseeked = function () {
          var thumb = '';
          try { var c = document.createElement('canvas'); c.width = 160; c.height = 90; c.getContext('2d').drawImage(v, 0, 0, 160, 90); thumb = c.toDataURL('image/jpeg', .7); } catch (e) {}
          resolve({ duration: d, thumb: thumb });
        };
      };
      v.onerror = function () { resolve(null); };
      v.src = url;
    });
  }
  function addMedia(url, name, remote, thumb) {
    return probe(url, remote).then(function (info) {
      if (!info || !isFinite(info.duration)) { toast("Couldn't open " + name); return null; }
      var m = { id: uid(), name: name, url: url, duration: info.duration, thumb: thumb || info.thumb, remote: !!remote };
      media.push(m); renderMedia(); return m;
    });
  }
  function renderMedia() {
    var list = $('mediaList');
    list.querySelectorAll('.mitem').forEach(function (n) { n.remove(); });
    $('mediaEmpty').style.display = media.length ? 'none' : '';
    media.forEach(function (m) {
      var d = document.createElement('div'); d.className = 'mitem'; d.draggable = true; d.title = m.name;
      d.innerHTML = (m.thumb ? '<img src="' + m.thumb + '" alt="">' : '<video muted preload="metadata"></video>') +
        '<span class="nm"></span><span class="dur">' + fmt(m.duration) + '</span><button class="add" title="Add to timeline">+</button>';
      d.querySelector('.nm').textContent = m.name;
      if (!m.thumb) d.querySelector('video').src = m.url;
      d.querySelector('.add').onclick = function (e) { e.stopPropagation(); appendClip(m); };
      d.ondblclick = function () { appendClip(m); };
      d.ondragstart = function (e) { e.dataTransfer.setData('text/x-media', m.id); };
      list.appendChild(d);
    });
  }
  function appendClip(m, at) {
    snapshot();
    var c = { id: uid(), mediaId: m.id, in: 0, out: m.duration, speed: 1, volume: 1 };
    if (at == null || at > clips.length) clips.push(c); else clips.splice(at, 0, c);
    sel = c.id; render(); seek(startOf(clips.indexOf(c)));
  }
  $('fileIn').onchange = function () {
    Array.prototype.forEach.call(this.files, function (f) { addMedia(URL.createObjectURL(f), f.name, false); });
    this.value = '';
  };

  // Library
  $('libBtn').onclick = function () {
    $('libModal').hidden = false; var g = $('libGrid'); g.innerHTML = '<p class="muted">Loading…</p>';
    fetch('/api/my-library', { credentials: 'same-origin' }).then(function (r) {
      if (r.status === 401) throw new Error('login');
      return r.json();
    }).then(function (d) {
      var vids = (d && d.videos) || [];
      if (!vids.length) { g.innerHTML = '<p class="muted">No videos in your Library yet.</p>'; return; }
      g.innerHTML = '';
      vids.forEach(function (v) {
        var it = document.createElement('div'); it.className = 'mitem';
        it.innerHTML = v.thumb ? '<img alt="">' : '<video muted preload="metadata"></video>';
        if (v.thumb) it.querySelector('img').src = v.thumb; else it.querySelector('video').src = v.url;
        var nm = document.createElement('span'); nm.className = 'nm'; nm.textContent = (v.prompt || 'Video').slice(0, 40); it.appendChild(nm);
        it.onclick = function () { $('libModal').hidden = true; toast('Adding…'); addMedia(v.url, (v.prompt || 'Library video').slice(0, 40), true, v.thumb); };
        g.appendChild(it);
      });
    }).catch(function (e) {
      g.innerHTML = e.message === 'login' ? '<p class="muted"><a href="/login?next=/percfectproductions" style="color:#39c0e6">Log in</a> to use your Library.</p>' : '<p class="muted">Could not load your Library.</p>';
    });
  };
  $('libClose').onclick = function () { $('libModal').hidden = true; };

  // ── timeline render ──────────────────────────────────────
  function render() {
    var track = $('track'), T = total();
    track.querySelectorAll('.clip').forEach(function (n) { n.remove(); });
    $('trackEmpty').style.display = clips.length ? 'none' : '';
    var width = Math.max(($('tlScroll').clientWidth - 32), (T + 5) * zoom);
    $('tlInner').style.width = (width + 32) + 'px';
    // ruler
    var ruler = $('ruler'); ruler.innerHTML = '';
    var step = zoom >= 120 ? 1 : zoom >= 40 ? 2 : zoom >= 15 ? 5 : 10;
    for (var s = 0; s * zoom <= width; s += step) {
      var tk = document.createElement('div'); tk.className = 'tick'; tk.style.left = (s * zoom) + 'px'; tk.textContent = fmt(s).replace('.0', ''); ruler.appendChild(tk);
      if (step > 1) for (var k = 1; k < step; k++) { var mn = document.createElement('div'); mn.className = 'tick minor'; mn.style.left = ((s + k) * zoom) + 'px'; ruler.appendChild(mn); }
    }
    clips.forEach(function (c, i) {
      var m = mediaOf(c), d = document.createElement('div');
      d.className = 'clip' + (c.id === sel ? ' sel' : ''); d.style.width = Math.max(14, len(c) * zoom - 2) + 'px';
      if (m && m.thumb) d.style.backgroundImage = 'url(' + m.thumb + ')';
      d.innerHTML = '<div class="h l"></div><span class="cl"></span><span class="cd">' + fmt(len(c)) + (c.speed !== 1 ? ' · ' + c.speed + 'x' : '') + '</span><div class="h r"></div>';
      d.querySelector('.cl').textContent = m ? m.name : 'clip';
      d.dataset.id = c.id;
      wireClip(d, c, i);
      track.appendChild(d);
    });
    $('tTotal').textContent = fmt(T);
    $('frameEmpty').style.display = clips.length ? 'none' : '';
    ['splitBtn', 'delBtn', 'dupBtn', 'exportBtn'].forEach(function (id) { $(id).disabled = !clips.length; });
    $('undoBtn').disabled = !undoStack.length; $('redoBtn').disabled = !redoStack.length;
    renderProps(); drawPlayhead();
  }
  function drawPlayhead() {
    $('playhead').style.left = (16 + playhead * zoom) + 'px';
    $('tNow').textContent = fmt(playhead);
  }

  function wireClip(el, c, i) {
    // select + seek to the click point
    el.addEventListener('mousedown', function (e) {
      if (e.target.classList.contains('h')) return;
      sel = c.id;
      var rect = el.getBoundingClientRect();
      var t = startOf(i) + Math.min(len(c), Math.max(0, (e.clientX - rect.left) / zoom));
      render(); seek(t);
      startReorder(e, c);
    });
    // trim handles
    el.querySelectorAll('.h').forEach(function (h) {
      h.addEventListener('mousedown', function (e) {
        e.preventDefault(); e.stopPropagation(); sel = c.id; snapshot();
        var left = h.classList.contains('l'), x0 = e.clientX, in0 = c.in, out0 = c.out, m = mediaOf(c);
        function mv(ev) {
          var dt = (ev.clientX - x0) / zoom * (c.speed || 1);
          if (left) c.in = Math.min(Math.max(0, in0 + dt), c.out - 0.1);
          else c.out = Math.max(Math.min(m.duration, out0 + dt), c.in + 0.1);
          render(); seek(left ? startOf(clips.indexOf(c)) : startOf(clips.indexOf(c)) + len(c) - 0.05);
        }
        function up() { document.removeEventListener('mousemove', mv); document.removeEventListener('mouseup', up); }
        document.addEventListener('mousemove', mv); document.addEventListener('mouseup', up);
      });
    });
  }

  // drag a clip sideways to move it
  function startReorder(e, c) {
    var x0 = e.clientX, moved = false, mark = null;
    function target(x) {
      var els = Array.prototype.slice.call($('track').querySelectorAll('.clip'));
      for (var k = 0; k < els.length; k++) { var r = els[k].getBoundingClientRect(); if (x < r.left + r.width / 2) return { at: k, x: r.left }; }
      var last = els[els.length - 1].getBoundingClientRect(); return { at: els.length, x: last.right };
    }
    function mv(ev) {
      if (!moved && Math.abs(ev.clientX - x0) < 6) return;
      moved = true;
      var tgt = target(ev.clientX), inner = $('tlInner').getBoundingClientRect();
      if (!mark) { mark = document.createElement('div'); mark.className = 'drop-mark'; $('track').appendChild(mark); }
      mark.style.left = (tgt.x - inner.left - 16) + 'px';
    }
    function up(ev) {
      document.removeEventListener('mousemove', mv); document.removeEventListener('mouseup', up);
      if (mark) mark.remove();
      if (!moved) return;
      var from = clips.indexOf(c), to = target(ev.clientX).at;
      if (to === from || to === from + 1) return;
      snapshot(); clips.splice(from, 1); if (to > from) to--; clips.splice(to, 0, c);
      render(); seek(startOf(clips.indexOf(c)));
    }
    document.addEventListener('mousemove', mv); document.addEventListener('mouseup', up);
  }

  // drop media from the bin onto the timeline
  var trackEl = $('track');
  trackEl.addEventListener('dragover', function (e) { e.preventDefault(); });
  trackEl.addEventListener('drop', function (e) {
    e.preventDefault();
    var id = e.dataTransfer.getData('text/x-media'), m = media.filter(function (x) { return x.id === id; })[0];
    if (m) {
      var els = Array.prototype.slice.call(trackEl.querySelectorAll('.clip')), at = els.length;
      for (var k = 0; k < els.length; k++) { var r = els[k].getBoundingClientRect(); if (e.clientX < r.left + r.width / 2) { at = k; break; } }
      appendClip(m, at); return;
    }
    if (e.dataTransfer.files && e.dataTransfer.files.length) {
      Array.prototype.forEach.call(e.dataTransfer.files, function (f) {
        if (/^video\//.test(f.type)) addMedia(URL.createObjectURL(f), f.name, false).then(function (mm) { if (mm) appendClip(mm); });
      });
    }
  });

  // click / drag on the ruler to move the playhead
  function rulerSeek(e) { var r = $('tlInner').getBoundingClientRect(); seek(Math.min(total(), Math.max(0, (e.clientX - r.left - 16) / zoom))); }
  $('ruler').addEventListener('mousedown', function (e) {
    pause(); rulerSeek(e);
    function mv(ev) { rulerSeek(ev); }
    function up() { document.removeEventListener('mousemove', mv); document.removeEventListener('mouseup', up); }
    document.addEventListener('mousemove', mv); document.addEventListener('mouseup', up);
  });
  $('playhead').querySelector('span').addEventListener('mousedown', function (e) { e.preventDefault(); $('ruler').dispatchEvent(new MouseEvent('mousedown', e)); });

  // ── player ───────────────────────────────────────────────
  function load(idx, local, autoplay) {
    var c = clips[idx], m = c && mediaOf(c);
    if (!m) return;
    var t = c.in + local * (c.speed || 1);
    var go = function () { pv.currentTime = Math.min(t, c.out - 0.01); pv.playbackRate = c.speed || 1; pv.volume = c.volume; if (autoplay) pv.play().catch(function () {}); };
    if (cur.idx !== idx || pv.dataset.mid !== m.id) {
      cur.idx = idx; pv.dataset.mid = m.id;
      if (m.remote) pv.crossOrigin = 'anonymous'; else pv.removeAttribute('crossorigin');
      pv.src = m.url; pv.onloadeddata = function () { pv.onloadeddata = null; go(); };
    } else { cur.idx = idx; go(); }
  }
  function seek(t) {
    playhead = Math.max(0, Math.min(t, total())); drawPlayhead();
    if (!clips.length) { pv.removeAttribute('src'); pv.load(); cur.idx = -1; return; }
    var at = clipAt(playhead); load(at.idx, at.local, playing);
  }
  function play() {
    if (!clips.length) return;
    if (playhead >= total() - 0.05) playhead = 0;
    playing = true; $('playBtn').textContent = '❚❚';
    var at = clipAt(playhead); load(at.idx, at.local, true); requestAnimationFrame(tick);
  }
  function pause() { playing = false; $('playBtn').textContent = '▶'; pv.pause(); }
  function tick() {
    if (!playing) return;
    var c = clips[cur.idx];
    if (c && !pv.paused) {
      playhead = startOf(cur.idx) + (pv.currentTime - c.in) / (c.speed || 1);
      if (pv.currentTime >= c.out - 0.04 || pv.ended) {
        if (cur.idx < clips.length - 1) { load(cur.idx + 1, 0, true); }
        else { playhead = total(); pause(); }
      }
      drawPlayhead();
      var sc = $('tlScroll'), x = 16 + playhead * zoom;
      if (x > sc.scrollLeft + sc.clientWidth - 40) sc.scrollLeft = x - 60;
    }
    requestAnimationFrame(tick);
  }
  $('playBtn').onclick = function () { playing ? pause() : play(); };
  $('toStart').onclick = function () { pause(); seek(0); $('tlScroll').scrollLeft = 0; };

  // ── edit tools ───────────────────────────────────────────
  function split() {
    if (!clips.length) return;
    var at = clipAt(playhead), c = clips[at.idx];
    var cutSrc = c.in + at.local * (c.speed || 1);
    if (cutSrc - c.in < 0.1 || c.out - cutSrc < 0.1) { toast('Move the playhead inside a clip to split it'); return; }
    snapshot();
    var b = { id: uid(), mediaId: c.mediaId, in: cutSrc, out: c.out, speed: c.speed, volume: c.volume };
    c.out = cutSrc; clips.splice(at.idx + 1, 0, b); sel = b.id; render(); drawPlayhead();
  }
  function del() {
    var i = clips.findIndex(function (c) { return c.id === sel; });
    if (i < 0) { var at = clipAt(playhead); i = at.idx; }
    if (i < 0) return;
    snapshot(); clips.splice(i, 1); sel = clips[Math.min(i, clips.length - 1)] ? clips[Math.min(i, clips.length - 1)].id : null;
    render(); seek(Math.min(startOf(Math.min(i, clips.length)), total()));
  }
  function dup() {
    var i = clips.findIndex(function (c) { return c.id === sel; }); if (i < 0) return;
    snapshot(); var c = JSON.parse(JSON.stringify(clips[i])); c.id = uid(); clips.splice(i + 1, 0, c); sel = c.id; render(); seek(startOf(i + 1));
  }
  $('splitBtn').onclick = split; $('delBtn').onclick = del; $('dupBtn').onclick = dup;
  $('undoBtn').onclick = function () { if (!undoStack.length) return; redoStack.push(JSON.stringify({ clips: clips, sel: sel })); restore(undoStack.pop()); };
  $('redoBtn').onclick = function () { if (!redoStack.length) return; undoStack.push(JSON.stringify({ clips: clips, sel: sel })); restore(redoStack.pop()); };
  $('zoomIn').onclick = function () { zoom = Math.min(400, zoom * 1.5); render(); };
  $('zoomOut').onclick = function () { zoom = Math.max(4, zoom / 1.5); render(); };
  $('zoomFit').onclick = function () { var T = total() || 10; zoom = Math.max(4, ($('tlScroll').clientWidth - 60) / T); render(); };
  document.addEventListener('keydown', function (e) {
    if (/INPUT|TEXTAREA|SELECT/.test(e.target.tagName)) return;
    if (e.code === 'Space') { e.preventDefault(); playing ? pause() : play(); }
    else if (e.key === 's' || e.key === 'S') { if (!e.ctrlKey && !e.metaKey) split(); }
    else if (e.key === 'Delete' || e.key === 'Backspace') { e.preventDefault(); del(); }
    else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'd') { e.preventDefault(); dup(); }
    else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'z') { e.preventDefault(); (e.shiftKey ? $('redoBtn') : $('undoBtn')).click(); }
    else if (e.key === 'ArrowLeft') seek(playhead - (e.shiftKey ? 1 : 1 / 30));
    else if (e.key === 'ArrowRight') seek(playhead + (e.shiftKey ? 1 : 1 / 30));
  });

  // ── settings panel ───────────────────────────────────────
  function renderProps() {
    var box = $('clipProps'), c = clips.filter(function (x) { return x.id === sel; })[0];
    if (!c) { box.innerHTML = '<p class="muted">Select a clip on the timeline to edit it.</p>'; return; }
    var m = mediaOf(c);
    box.innerHTML =
      '<div class="muted" style="font-weight:700;color:#eef4f9"></div>' +
      '<label class="lbl">Start / End (seconds in source)</label>' +
      '<div class="row2"><input class="num" id="pIn" type="number" step="0.1" min="0"><input class="num" id="pOut" type="number" step="0.1"></div>' +
      '<label class="lbl">Speed</label><div class="seg" id="pSpeed">' + [0.5, 1, 1.5, 2].map(function (s) { return '<button data-s="' + s + '"' + (c.speed === s ? ' class="on"' : '') + '>' + s + 'x</button>'; }).join('') + '</div>' +
      '<label class="lbl">Volume <span id="pVolV"></span></label><input type="range" id="pVol" min="0" max="1" step="0.05">' +
      '<div class="row2" style="margin-top:6px"><button class="tbtn" id="pDup">⧉ Duplicate</button><button class="tbtn" id="pDel">🗑 Delete</button></div>' +
      (m && m.remote ? '<a class="tbtn" style="justify-content:center" href="/percfectstudios/videos">Extend with AI →</a>' : '');
    box.firstChild.textContent = m ? m.name : 'Clip';
    $('pIn').value = c.in.toFixed(1); $('pOut').value = c.out.toFixed(1); $('pOut').max = m ? m.duration.toFixed(1) : '';
    $('pVol').value = c.volume; $('pVolV').textContent = Math.round(c.volume * 100) + '%';
    $('pIn').onchange = function () { snapshot(); c.in = Math.min(Math.max(0, +this.value || 0), c.out - 0.1); render(); };
    $('pOut').onchange = function () { snapshot(); c.out = Math.max(Math.min(m.duration, +this.value || 0), c.in + 0.1); render(); };
    $('pSpeed').querySelectorAll('button').forEach(function (b) { b.onclick = function () { snapshot(); c.speed = +b.dataset.s; render(); seek(playhead); }; });
    $('pVol').oninput = function () { c.volume = +this.value; $('pVolV').textContent = Math.round(c.volume * 100) + '%'; if (clips[cur.idx] === c) pv.volume = c.volume; };
    $('pDup').onclick = dup; $('pDel').onclick = del;
  }
  function setSeg(id, key, val) { $(id).querySelectorAll('button').forEach(function (b) { b.classList.toggle('on', b.dataset[key] === val); }); }
  $('aspectSeg').onclick = function (e) {
    var a = e.target.dataset.a; if (!a) return; aspect = a; setSeg('aspectSeg', 'a', a);
    $('frame').style.aspectRatio = a.replace(':', '/');
  };
  $('fitSeg').onclick = function (e) {
    var f = e.target.dataset.f; if (!f) return; fit = f; setSeg('fitSeg', 'f', f);
    $('frame').classList.toggle('contain', f === 'contain');
  };

  // ── export (canvas + MediaRecorder, all in the browser) ──
  $('exportBtn').onclick = function () {
    if (!clips.length) return;
    pause();
    var W = aspect === '9:16' ? 720 : aspect === '1:1' ? 1080 : 1280, H = aspect === '9:16' ? 1280 : aspect === '1:1' ? 1080 : 720;
    var canvas = document.createElement('canvas'); canvas.width = W; canvas.height = H;
    var ctx = canvas.getContext('2d');
    var v = document.createElement('video'); v.playsInline = true; v.crossOrigin = 'anonymous';
    var mime = ['video/mp4;codecs=avc1,mp4a', 'video/mp4', 'video/webm;codecs=vp9,opus', 'video/webm'].filter(function (t) { return window.MediaRecorder && MediaRecorder.isTypeSupported(t); })[0];
    if (!mime) { toast('This browser cannot export video. Try Chrome or Edge.'); return; }
    var stream = canvas.captureStream(30), actx, dest;
    try {
      actx = new (window.AudioContext || window.webkitAudioContext)();
      dest = actx.createMediaStreamDestination();
      actx.createMediaElementSource(v).connect(dest);
      dest.stream.getAudioTracks().forEach(function (t) { stream.addTrack(t); });
    } catch (e) { /* no audio track */ }
    var rec, chunks = [];
    try { rec = new MediaRecorder(stream, { mimeType: mime, videoBitsPerSecond: 6e6 }); }
    catch (e) { toast('Export could not start in this browser.'); return; }
    rec.ondataavailable = function (e) { if (e.data.size) chunks.push(e.data); };
    var T = total(), done = 0, idx = 0, raf, gain = null;
    $('expModal').hidden = false; $('expDl').hidden = true; $('expBar').style.width = '0%'; $('expMsg').textContent = 'Rendering in your browser. Keep this tab open.';
    function draw() {
      var vw = v.videoWidth || W, vh = v.videoHeight || H;
      var s = fit === 'cover' ? Math.max(W / vw, H / vh) : Math.min(W / vw, H / vh);
      ctx.fillStyle = '#000'; ctx.fillRect(0, 0, W, H);
      try { ctx.drawImage(v, (W - vw * s) / 2, (H - vh * s) / 2, vw * s, vh * s); } catch (e) {}
      var c = clips[idx];
      if (c) $('expBar').style.width = Math.min(100, (done + (v.currentTime - c.in) / c.speed) / T * 100) + '%';
      if (c && (v.currentTime >= c.out - 0.03 || v.ended)) { done += len(c); next(); return; }
      raf = requestAnimationFrame(draw);
    }
    function next() {
      idx++; cancelAnimationFrame(raf);
      if (idx >= clips.length) { v.pause(); rec.stop(); return; }
      playClip();
    }
    function playClip() {
      var c = clips[idx], m = mediaOf(c);
      v.src = m.url; v.playbackRate = c.speed; v.volume = c.volume;
      v.onloadeddata = function () {
        v.onloadeddata = null; v.currentTime = c.in;
        v.onseeked = function () { v.onseeked = null; v.play().then(function () { raf = requestAnimationFrame(draw); }).catch(function () { fail(); }); };
      };
      v.onerror = fail;
    }
    function fail() { try { rec.stop(); } catch (e) {} $('expMsg').textContent = "Export stopped: one of the clips couldn't be read. Library videos must allow downloads."; }
    rec.onstop = function () {
      if (actx) actx.close();
      if (!chunks.length) return;
      var blob = new Blob(chunks, { type: mime.split(';')[0] });
      var a = $('expDl'); a.href = URL.createObjectURL(blob);
      a.download = 'percfect-production.' + (mime.indexOf('mp4') >= 0 ? 'mp4' : 'webm');
      a.hidden = false; $('expBar').style.width = '100%'; $('expMsg').textContent = 'Done! ' + fmt(T) + ' video ready.';
    };
    rec.start(250); idx = 0; playClip();
  };
  $('expClose').onclick = function () { $('expModal').hidden = true; };

  window.addEventListener('resize', render);
  render();
})();
