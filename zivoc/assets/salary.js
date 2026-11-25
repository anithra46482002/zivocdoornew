(function () {
  var form = document.querySelector('form.sal-form');
  if (form) {
    var all = form.querySelector('[data-pc-all]');
    var label = form.querySelector('[data-pc-selected]');
    var button = form.querySelector('[data-pc-submit]');
    var rows = function () { return Array.prototype.slice.call(form.querySelectorAll('[data-pc-row]:not(:disabled)')); };
    var picked = function () { return rows().filter(function (c) { return c.checked; }); };
    var update = function () {
      var n = picked().length;
      label.textContent = n + ' selected';
      button.disabled = n === 0;
      if (all) all.checked = n > 0 && n === rows().length;
    };
    form.addEventListener('change', function (e) {
      if (e.target === all) rows().forEach(function (c) { c.checked = all.checked; });
      update();
    });
    form.addEventListener('submit', function (e) {
      var n = picked().length;
      var text = button.textContent.trim() === 'Approve Selected' ? 'Approve ' + n + ' salary submission' + (n === 1 ? '' : 's') + '?' : 'Send ' + n + ' employee' + (n === 1 ? '' : 's') + ' to finance for approval?';
      if (!n || !confirm(text)) e.preventDefault();
    });
    update();
  }
  document.querySelectorAll('form.sal-tpl').forEach(function (tpl) {
    var box = tpl.querySelector('[data-sal-rows]');
    var model = tpl.querySelector('[data-sal-tpl]');
    var next = Date.now();
    tpl.addEventListener('click', function (e) {
      if (e.target.closest('[data-sal-add]')) {
        var holder = document.createElement('div');
        holder.innerHTML = model.innerHTML.replace(/__I__/g, String(next++));
        while (holder.firstElementChild) box.appendChild(holder.firstElementChild);
      }
      var del = e.target.closest('[data-sal-del]');
      if (del) del.closest('[data-sal-row]').remove();
    });
    if (!box.children.length) tpl.querySelector('[data-sal-add]').click();
  });
})();
