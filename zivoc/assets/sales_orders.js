(function () {
  var busy = false;
  function refresh() {
    var box = document.getElementById('so-data');
    if (!box || busy || document.hidden || (document.activeElement && document.activeElement.hasAttribute('data-so-assign'))) return;
    busy = true;
    fetch(location.pathname + location.search, {credentials: 'same-origin'})
      .then(function (r) { return r.ok ? r.text() : ''; })
      .then(function (html) {
        if (!html) return;
        var fresh = new DOMParser().parseFromString(html, 'text/html').getElementById('so-data');
        var current = document.getElementById('so-data');
        if (fresh && current) current.innerHTML = fresh.innerHTML;
      })
      .catch(function () {})
      .then(function () { busy = false; });
  }
  setInterval(refresh, 60000);
  document.addEventListener('change', function (e) { var s = e.target.closest && e.target.closest('[data-so-limit]'); if (s && s.form) s.form.submit(); });
document.addEventListener('change', function (e) { var s = e.target.closest && e.target.closest('[data-so-assign]'); if (s && s.form) s.form.submit(); });
  document.addEventListener('visibilitychange', function () { if (!document.hidden) refresh(); });
})();
