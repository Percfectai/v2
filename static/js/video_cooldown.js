/* After a video button is pressed, ignore video buttons for 15 seconds
   so a double tap can never start two videos. */
(function () {
  var WAIT = 15000, last = 0;
  var SEL = '#vid-btn,#vid-mature-btn,#extend-btn,#extend-mature-btn,#vid-retry-btn,[onclick*="redoVideo"]';
  document.addEventListener('click', function (e) {
    var b = e.target.closest && e.target.closest(SEL);
    if (!b) return;
    var left = WAIT - (Date.now() - last);
    if (left > 0) {
      e.preventDefault(); e.stopImmediatePropagation();
      var n = document.getElementById('vid-cd-toast') || document.body.appendChild(Object.assign(document.createElement('div'), {id: 'vid-cd-toast'}));
      n.style.cssText = 'position:fixed;left:50%;bottom:24px;transform:translateX(-50%);background:#222;color:#fff;padding:10px 16px;border-radius:10px;z-index:99999;font:600 14px system-ui';
      n.textContent = 'Video started. You can make another in ' + Math.ceil(left / 1000) + 's.';
      clearTimeout(n._t); n._t = setTimeout(function () { n.remove(); }, 2000);
      return;
    }
    last = Date.now();
  }, true);
})();
