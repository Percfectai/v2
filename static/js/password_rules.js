// Live password checklist + show/hide. Same rules as the server
// (password_reset._password_errors): 8+ chars, upper, lower, number, symbol.
(function () {
  'use strict';
  var RULES = [
    ['len', 'At least 8 characters', function (p) { return p.length >= 8; }],
    ['upper', 'One uppercase letter', function (p) { return /[A-Z]/.test(p); }],
    ['lower', 'One lowercase letter', function (p) { return /[a-z]/.test(p); }],
    ['num', 'One number', function (p) { return /[0-9]/.test(p); }],
    ['sym', 'One symbol', function (p) { return /[^A-Za-z0-9]/.test(p); }]
  ];
  document.querySelectorAll('[data-pw-rules]').forEach(function (ul) {
    var input = document.getElementById(ul.getAttribute('data-pw-rules'));
    if (!input) return;
    ul.innerHTML = RULES.map(function (r) { return '<li data-r="' + r[0] + '">' + r[1] + '</li>'; }).join('');
    function check() {
      var p = input.value || '', all = true;
      RULES.forEach(function (r) {
        var ok = r[2](p); if (!ok) all = false;
        ul.querySelector('[data-r="' + r[0] + '"]').classList.toggle('ok', ok);
      });
      input.setCustomValidity(all || !p ? '' : 'Password does not meet all the rules yet.');
    }
    input.addEventListener('input', check); check();
  });
  document.querySelectorAll('[data-pw-match]').forEach(function (input) {
    var other = document.getElementById(input.getAttribute('data-pw-match'));
    function check() { input.setCustomValidity(input.value && other && input.value !== other.value ? "Passwords don't match." : ''); }
    input.addEventListener('input', check); if (other) other.addEventListener('input', check);
  });
  document.querySelectorAll('.pw-toggle').forEach(function (btn) {
    btn.addEventListener('click', function () {
      var input = btn.parentNode.querySelector('input');
      var show = input.type === 'password';
      input.type = show ? 'text' : 'password';
      btn.textContent = show ? 'Hide' : 'Show';
    });
  });
})();
