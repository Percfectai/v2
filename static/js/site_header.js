// Same header as templates/partials/site_header.html, for static pages and apps
// that are not rendered by Flask. Replaces any element marked data-pf-replace.
(function () {
  'use strict';
  if (document.getElementById('pfHeader')) return;
  var link = document.createElement('link');
  link.rel = 'stylesheet'; link.href = '/static/css/site_header.css?v=1';
  document.head.appendChild(link);
  var h = document.createElement('header');
  h.className = 'pf-header'; h.id = 'pfHeader';
  h.innerHTML = '<a class="pf-logo" href="/" aria-label="PercfectAI home"><img src="/static/layouts/percfect-site/home/logo-clear.png" alt="PercfectAI"></a>' +
    '<div class="pf-right" id="pfRight"></div>';
  function mount() {
    document.querySelectorAll('[data-pf-replace]').forEach(function (n) { n.remove(); });
    document.body.insertBefore(h, document.body.firstChild);
    var right = document.getElementById('pfRight');
    var next = encodeURIComponent(location.pathname);
    function refreshChip() {
      var chip = right.querySelector('.pf-chip');
      if (!chip) return;
      fetch('/api/user-credits', { credentials: 'same-origin', cache: 'no-store', headers: { Accept: 'application/json' } })
        .then(function (r) { return r.ok ? r.json() : null; })
        .then(function (d) { if (d) chip.innerHTML = Number(d.credits || 0).toLocaleString() + '&nbsp;credits'; })
        .catch(function () {});
    }
    window.pfRefreshCredits = refreshChip;
    window.addEventListener('pf:credits-changed', refreshChip);
    fetch('/api/user-credits', { credentials: 'same-origin', headers: { Accept: 'application/json' } })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (d) {
        right.innerHTML = d
          ? '<a class="pf-chip" href="/credits">' + Number(d.credits || 0).toLocaleString() + '&nbsp;credits</a><a class="pf-btn" href="/re-up">Re-Up</a>'
          : '<a class="pf-btn pf-ghost" href="/register">Create account</a><a class="pf-btn" href="/login?next=' + next + '">Login</a>';
      })
      .catch(function () {
        right.innerHTML = '<a class="pf-btn pf-ghost" href="/register">Create account</a><a class="pf-btn" href="/login?next=' + next + '">Login</a>';
      });
  }
  if (document.body) mount(); else document.addEventListener('DOMContentLoaded', mount);
  var t = document.createElement("script"); t.src = "/static/js/pf_library_tray.js?v=1"; t.defer = true; document.head.appendChild(t);
})();
