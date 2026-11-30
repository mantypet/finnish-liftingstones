// Filter and sort for the stone and source lists. Works without it too.
(function () {
  var table = document.getElementById('list');
  if (!table) return;
  var body = table.tBodies[0];
  var input = document.getElementById('filter');
  function norm(s) { return s.toLowerCase().normalize('NFD').replace(/[̀-ͯ]/g, ''); }
  if (input) {
    input.addEventListener('input', function () {
      var q = norm(input.value.trim());
      Array.prototype.forEach.call(body.rows, function (row) {
        row.hidden = q && norm(row.textContent).indexOf(q) === -1;
      });
    });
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
