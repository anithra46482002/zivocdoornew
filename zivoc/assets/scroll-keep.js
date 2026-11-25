(function () {
  var here = function () { return location.pathname + location.search; };
  var read = function (key) {
    try { return JSON.parse(sessionStorage.getItem(key) || 'null'); } catch (e) { return null; }
  };
  var write = function (key, value) {
    try { sessionStorage.setItem(key, JSON.stringify(value)); } catch (e) {}
  };
  document.addEventListener('submit', function (e) {
    var f = e.target;
    if (f && f.tagName === 'FORM' && String(f.method).toLowerCase() === 'post') write('zv-scroll-post', { url: here(), y: window.pageYOffset });
  }, true);
  window.addEventListener('pagehide', function () { write('zv-scroll-last', { url: here(), y: window.pageYOffset }); });
  var nav = (performance.getEntriesByType && performance.getEntriesByType('navigation')[0]) || {};
  var y = null;
  var post = read('zv-scroll-post');
  if (post && post.url === here()) {
    y = post.y;
    try { sessionStorage.removeItem('zv-scroll-post'); } catch (e) {}
  } else if (nav.type === 'reload') {
    var last = read('zv-scroll-last');
    if (last && last.url === here()) y = last.y;
  }
  if (y === null || !y) return;
  if ('scrollRestoration' in history) history.scrollRestoration = 'manual';
  var go = function () { window.scrollTo(0, y); };
  go();
  document.addEventListener('DOMContentLoaded', go);
  window.addEventListener('load', go);
  setTimeout(go, 150);
  setTimeout(go, 400);
})();
