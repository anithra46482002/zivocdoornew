(function () {
  var busy = false;
  function refresh() {
    var card = document.getElementById('so-card');
    if (!card || busy || document.hidden) return;
    busy = true;
    fetch('/?page=sales_orders', {credentials: 'same-origin'})
      .then(function (r) { return r.ok ? r.text() : ''; })
      .then(function (html) {
        if (!html) return;
        var fresh = new DOMParser().parseFromString(html, 'text/html').getElementById('so-card');
        var current = document.getElementById('so-card');
        if (fresh && current) current.innerHTML = fresh.innerHTML;
      })
      .catch(function () {})
      .then(function () { busy = false; });
  }
  setInterval(refresh, 60000);
  document.addEventListener('visibilitychange', function () { if (!document.hidden) refresh(); });
})();
