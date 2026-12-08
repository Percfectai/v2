/* Percfect Studios (Photos · Videos · Characters) — front-end helpers only.
   - Cost row shown above Generate: price from /api/price (price_labels.js -> PercfectPrices.last),
     balance from /api/user-credits (single `credits` column).
   - Prompt bar auto-grow (120 to 240px).
   - Characters: attaches the existing saved-prompts bar to #desc.
   No new endpoints; generation, refs, settings and saved prompts stay on the existing page JS. */
(function () {
  var body = document.body;
  if (!body || !body.classList.contains('studios-v3')) return;
  var bal = null;
  var fmt = function (n) { return Number(n).toLocaleString('en-US'); };
  var spicy = function () { return body.classList.contains('spicy-mode'); };

  function readBalance() {
    fetch('/api/user-credits', { credentials: 'same-origin' })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (d) { if (d && d.credits != null) { bal = parseInt(d.credits, 10) || 0; render(); } })
      .catch(function () {});
  }

  function costFor(kind) {
    if (kind === 'character') return typeof window.genCost === 'function' ? window.genCost() : null;
    var p = (window.PercfectPrices || {}).last;
    if (!p) return null;
    if (kind === 'image') return spicy() ? p.image_spicy : p.image;
    if (kind === 'video') return spicy() ? p.video_spicy : p.video;
    if (kind === 'extend') return spicy() ? p.extend_spicy : p.extend;
    return null;
  }

  function render() {
    document.querySelectorAll('[data-sv3-cost]').forEach(function (box) {
      var c = costFor(box.getAttribute('data-sv3-cost'));
      if (c == null || isNaN(c)) { box.hidden = true; return; }
      c = Number(c); box.hidden = false;
      if (bal == null) { box.className = 'sv3-cost'; box.innerHTML = '<b>' + fmt(c) + (c === 1 ? ' credit' : ' credits') + '</b>'; return; }
      var after = bal - c;
      if (after < 0) {
        box.className = 'sv3-cost short';
        box.innerHTML = '<b>This costs ' + fmt(c) + (c === 1 ? ' credit.' : ' credits.') + ' You have ' + fmt(bal) + '.</b> <a href="/buy-credits">Get credits</a>';
      } else {
        box.className = 'sv3-cost' + (after < Math.max(100, c * 3) ? ' low' : '');
        box.innerHTML = '<b>' + fmt(c) + (c === 1 ? ' credit' : ' credits') + '</b><span>· ' + fmt(after) + ' left after</span>';
      }
    });
  }

  function grow(ta) {
    ta.style.height = 'auto';
    ta.style.height = Math.min(240, Math.max(120, ta.scrollHeight)) + 'px';
  }
  document.addEventListener('input', function (e) {
    var t = e.target;
    if (t && t.tagName === 'TEXTAREA' && t.closest('.prompt-bar-universal')) grow(t);
  });

  document.addEventListener('pf:price', render);
  new MutationObserver(render).observe(body, { attributes: true, attributeFilter: ['class'] });
  document.addEventListener('click', function (e) {
    if (e.target.closest && e.target.closest('.generate-btn')) setTimeout(readBalance, 6000);
  }, true);

  function start() {
    if (body.classList.contains('sv3-characters') && typeof window.initSavedPromptsUniversal === 'function') {
      window.initSavedPromptsUniversal({ selectors: [{ selector: '#desc', type: 'character' }] });
    }
    readBalance(); render();
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start); else start();
})();
