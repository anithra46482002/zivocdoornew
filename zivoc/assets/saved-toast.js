(function () {
  var KEY = 'zv-saved-flag';
  var SRC = '/assets/savedsound.mp3';
  var isSave = function (b) {
    if (!b) return false;
    var t = (b.textContent || b.value || b.getAttribute('aria-label') || '').trim();
    return /\b(save|update)/i.test(t) && !/delete|remove/i.test(t);
  };
  document.addEventListener('submit', function (e) {
    var f = e.target;
    if (!f || f.tagName !== 'FORM' || String(f.method).toLowerCase() !== 'post') return;
    var b = e.submitter || f.querySelector('button[type=submit],button:not([type]),input[type=submit]');
    if (!isSave(b)) return;
    setTimeout(function () {
      if (e.defaultPrevented) return;
      try { sessionStorage.setItem(KEY, '1'); } catch (err) {}
    }, 0);
  });
  var play = function () {
    try {
      var a = new Audio(SRC);
      var p = a.play();
      if (p && p.catch) p.catch(function () {
        var once = function () {
          document.removeEventListener('pointerdown', once, true);
          document.removeEventListener('keydown', once, true);
          a.play().catch(function () {});
        };
        document.addEventListener('pointerdown', once, true);
        document.addEventListener('keydown', once, true);
      });
    } catch (err) {}
  };
  var toast = function () {
    var el = document.createElement('div');
    el.className = 'zv-toast';
    el.setAttribute('role', 'status');
    el.innerHTML = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M5 12.5l4.5 4.5L19 7.5"/></svg><span>Saved</span>';
    document.body.appendChild(el);
    requestAnimationFrame(function () { el.classList.add('show'); });
    setTimeout(function () { el.classList.remove('show'); setTimeout(function () { el.remove(); }, 300); }, 2600);
  };
  var run = function () {
    var flagged = false;
    try { flagged = sessionStorage.getItem(KEY) === '1'; sessionStorage.removeItem(KEY); } catch (err) {}
    if (!flagged) return;
    var ok = null;
    document.querySelectorAll('.notice:not(.error)').forEach(function (n) {
      if (/saved successfully/i.test(n.textContent)) ok = n;
    });
    if (!ok) return;
    ok.remove();
    toast();
    play();
  };
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', run); else run();
})();
