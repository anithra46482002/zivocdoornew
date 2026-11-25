(function () {
  var form = document.querySelector('form.pc-form');
  if (!form) return;
  var all = form.querySelector('[data-pc-all]');
  var label = form.querySelector('[data-pc-selected]');
  var button = form.querySelector('[data-pc-submit]');
  function rows() { return Array.prototype.slice.call(form.querySelectorAll('[data-pc-row]')); }
  function update() {
    var picked = rows().filter(function (c) { return c.checked; });
    var total = picked.reduce(function (s, c) { return s + parseFloat(c.dataset.amount || 0); }, 0);
    label.textContent = picked.length + ' selected · ' + total.toFixed(2);
    button.disabled = picked.length === 0;
    if (all) all.checked = picked.length > 0 && picked.length === rows().length;
  }
  form.addEventListener('change', function (e) {
    if (e.target === all) rows().forEach(function (c) { c.checked = all.checked; });
    update();
  });
  form.addEventListener('submit', function (e) {
    var n = rows().filter(function (c) { return c.checked; }).length;
    if (!n || !confirm('Post ' + n + ' commission' + (n === 1 ? '' : 's') + ' to ERPNext as a Journal Entry?')) e.preventDefault();
  });
})();
