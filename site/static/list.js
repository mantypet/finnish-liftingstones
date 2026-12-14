// Filter and sort for the stone and source lists. Works without it too.
(function () {
  var table = document.getElementById('list');
  if (!table) return;
  var body = table.tBodies[0];
  var input = document.getElementById('filter');
  function norm(s) { return s.toLowerCase().normalize('NFD').replace(/[̀-ͯ]/g, ''); }
  var status = document.getElementById('filter-status');
  var clear = document.getElementById('filter-clear');
  function filter() {
    var q = norm(input.value.trim()), shown = 0;
    Array.prototype.forEach.call(body.rows, function (row) {
      row.hidden = !!q && norm(row.textContent).indexOf(q) === -1;
      if (!row.hidden) shown++;
    });
    if (clear) clear.hidden = !q;
    if (status) {
      // The count and the no-results message are read out by screen readers (role=status).
      status.textContent = shown ? status.dataset.count.replace('{shown}', shown).replace('{total}', body.rows.length)
                                 : status.dataset.none;
      status.classList.toggle('none', !shown);
    }
  }
  if (input) {
    input.addEventListener('input', filter);
    if (clear) clear.addEventListener('click', function () { input.value = ''; filter(); input.focus(); });
    if (input.value) filter();  // a value the browser kept after going back
  }
  if (table.classList.contains('sortable')) {
    Array.prototype.forEach.call(table.tHead.rows[0].cells, function (th, col) {
      th.tabIndex = 0;
      function sort() {
        var asc = th.getAttribute('aria-sort') !== 'ascending';
        Array.prototype.forEach.call(table.tHead.rows[0].cells, function (o) { o.removeAttribute('aria-sort'); });
        th.setAttribute('aria-sort', asc ? 'ascending' : 'descending');
        var rows = Array.prototype.slice.call(body.rows);
        rows.sort(function (a, b) {
          var x = a.cells[col], y = b.cells[col];
          x = x.dataset.sort != null ? x.dataset.sort : x.textContent.trim();
          y = y.dataset.sort != null ? y.dataset.sort : y.textContent.trim();
          var nx = parseFloat(x), ny = parseFloat(y);
          var c = (!isNaN(nx) && !isNaN(ny) && String(nx) === x && String(ny) === y) ? nx - ny : x.localeCompare(y, 'fi');
          return asc ? c : -c;
        });
        rows.forEach(function (r) { body.appendChild(r); });
      }
      th.addEventListener('click', sort);
      th.addEventListener('keydown', function (e) { if (e.key === 'Enter') sort(); });
    });
  }
})();
