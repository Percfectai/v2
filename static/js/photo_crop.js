/* Photos page crop tool: load a photo (file or the last result), drag a box, save it as a new PNG.
   The buttons in templates/percfectstudios.html (#photo-crop-*) call these. */
(function () {
  'use strict';
  var img = null, box = null, drag = null, scale = 1, ox = 0, oy = 0, name = 'photo';
  function $(id) { return document.getElementById(id); }
  function toast(msg) {
    var t = $('photo-crop-toast'); if (!t) return;
    t.textContent = msg; t.style.display = 'inline-block';
    clearTimeout(toast._t); toast._t = setTimeout(function () { t.style.display = 'none'; }, 2600);
  }
  function enable(on) {
    if ($('photo-crop-save')) $('photo-crop-save').disabled = !on;
    if ($('photo-crop-clear')) $('photo-crop-clear').disabled = !on;
    if ($('photo-crop-empty')) $('photo-crop-empty').style.display = on ? 'none' : '';
  }
  function draw() {
    var c = $('photo-crop-canvas'); if (!c) return;
    var g = c.getContext('2d');
    var w = c.parentNode.clientWidth || 640;
    c.width = w;
    if (!img) { c.height = 400; g.clearRect(0, 0, c.width, c.height); return; }
    scale = Math.min(w / img.naturalWidth, 520 / img.naturalHeight, 1);
    c.height = Math.round(img.naturalHeight * scale);
    ox = Math.round((w - img.naturalWidth * scale) / 2); oy = 0;
    g.clearRect(0, 0, c.width, c.height);
    g.drawImage(img, ox, oy, img.naturalWidth * scale, img.naturalHeight * scale);
    if (box && box.w > 2 && box.h > 2) {
      g.fillStyle = 'rgba(0,0,0,.55)';
      g.fillRect(0, 0, c.width, box.y); g.fillRect(0, box.y + box.h, c.width, c.height - box.y - box.h);
      g.fillRect(0, box.y, box.x, box.h); g.fillRect(box.x + box.w, box.y, c.width - box.x - box.w, box.h);
      g.strokeStyle = '#fff'; g.lineWidth = 2; g.setLineDash([6, 4]); g.strokeRect(box.x, box.y, box.w, box.h); g.setLineDash([]);
    }
  }
  function load(src, label) {
    var im = new Image();
    im.crossOrigin = 'anonymous';
    im.onload = function () { img = im; box = null; name = label || 'photo'; enable(true); draw(); toast('Drag a box on the photo, then Save crop.'); };
    im.onerror = function () {
      // A link that blocks cross-site reading: fetch the bytes instead, then load them locally.
      if (/^https?:/.test(src) && !load._retry) {
        load._retry = true;
        fetch(src).then(function (r) { return r.blob(); }).then(function (b) { load._retry = false; load(URL.createObjectURL(b), label); })
          .catch(function () { load._retry = false; toast("Couldn't open that photo."); });
      } else { load._retry = false; toast("Couldn't open that photo."); }
    };
    im.src = src;
  }
  function pos(e) {
    var c = $('photo-crop-canvas'), r = c.getBoundingClientRect(), p = e.touches ? e.touches[0] : e;
    return { x: Math.max(0, Math.min(c.width, (p.clientX - r.left) * c.width / r.width)),
             y: Math.max(0, Math.min(c.height, (p.clientY - r.top) * c.height / r.height)) };
  }
  function down(e) { if (!img) return; e.preventDefault(); drag = pos(e); box = { x: drag.x, y: drag.y, w: 0, h: 0 }; draw(); }
  function move(e) {
    if (!drag) return; e.preventDefault();
    var p = pos(e);
    box = { x: Math.min(drag.x, p.x), y: Math.min(drag.y, p.y), w: Math.abs(p.x - drag.x), h: Math.abs(p.y - drag.y) };
    draw();
  }
  function up() { drag = null; }

  window.photoCropSave = function () {
    if (!img) return toast('Load a photo first.');
    var b = (box && box.w > 4 && box.h > 4) ? box : { x: ox, y: oy, w: img.naturalWidth * scale, h: img.naturalHeight * scale };
    var sx = Math.max(0, (b.x - ox) / scale), sy = Math.max(0, (b.y - oy) / scale);
    var sw = Math.min(img.naturalWidth - sx, b.w / scale), sh = Math.min(img.naturalHeight - sy, b.h / scale);
    if (sw < 2 || sh < 2) return toast('Drag a box on the photo first.');
    var out = document.createElement('canvas'); out.width = Math.round(sw); out.height = Math.round(sh);
    out.getContext('2d').drawImage(img, sx, sy, sw, sh, 0, 0, out.width, out.height);
    try {
      out.toBlob(function (blob) {
        if (!blob) return toast("Couldn't save that crop.");
        var a = document.createElement('a'); a.href = URL.createObjectURL(blob);
        a.download = name.replace(/[^\w-]+/g, '_').slice(0, 40) + '-crop.png';
        document.body.appendChild(a); a.click(); a.remove();
        setTimeout(function () { URL.revokeObjectURL(a.href); }, 4000);
        toast('Crop saved.');
      }, 'image/png');
    } catch (e) { toast("Couldn't save that crop."); }
  };
  window.photoCropClear = function () { img = null; box = null; enable(false); draw(); };
  window.photoCropFromResult = function () {
    var r = $('img-result');
    var src = (r && r.getAttribute('src')) || '';
    if (!src) {
      var lib = (window._library && window._library.images) || [];
      if (lib[0]) src = lib[0].output_url;
    }
    if (!src) { var t = document.querySelector('#gallery-images img'); if (t) src = t.src; }
    if (!src) return toast('No result yet. Generate a photo or load one.');
    load(src, 'result');
  };
  function init() {
    var f = $('photo-crop-file'), c = $('photo-crop-canvas');
    if (!c) return;
    if (f) f.addEventListener('change', function () {
      var file = f.files && f.files[0]; if (!file) return;
      load(URL.createObjectURL(file), file.name.replace(/\.[^.]+$/, '')); f.value = '';
    });
    c.addEventListener('mousedown', down); window.addEventListener('mousemove', move); window.addEventListener('mouseup', up);
    c.addEventListener('touchstart', down, { passive: false }); c.addEventListener('touchmove', move, { passive: false }); c.addEventListener('touchend', up);
    window.addEventListener('resize', draw);
    draw();
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init); else init();
})();
