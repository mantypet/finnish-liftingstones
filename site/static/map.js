// Maps for Väkikivien juurilla. The big map reads the stone list from the
// JSON API (api/v1/stones.json); a stone page shows one point.
(function () {
  function tiles(map) {
    L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png', {
      maxZoom: 18,
      attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>'
    }).addTo(map);
  }
  function icon(isPrivate) {
    var size = isPrivate ? 24 : 16;
    return L.divIcon({ className: '', html: '<div class="stone-dot' + (isPrivate ? ' private' : '') + '"></div>',
      iconSize: [size, size], iconAnchor: [size / 2, size / 2], popupAnchor: [0, -size / 2] });
  }
  function esc(v) {
    return String(v == null ? '' : v).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }

  var big = document.getElementById('map');
  if (big) {
    var d = big.dataset, lang = d.lang, root = d.root;
    var map = L.map(big, { scrollWheelZoom: false }).setView([64.5, 26.0], 5);
    tiles(map);
    fetch(d.api).then(function (r) { return r.json(); }).then(function (data) {
      var bounds = [], shared = {}, placed = {};
      // Several stones can share one place centre: spread them in a small ring so each can be opened.
      data.stones.forEach(function (s) {
        if (s.point && s.point_hidden) shared[s.point.lat + ',' + s.point.lon] = (shared[s.point.lat + ',' + s.point.lon] || 0) + 1;
      });
      data.stones.forEach(function (s) {
        if (!s.point) return;
        var lat = s.point.lat, lon = s.point.lon, key = lat + ',' + lon;
        if (shared[key] > 1) {
          var i = placed[key] = (placed[key] || 0) + 1, a = 2 * Math.PI * i / shared[key];
          lat += 0.03 * Math.cos(a); lon += 0.06 * Math.sin(a);
        }
        var status = d['status' + s.status.charAt(0).toUpperCase() + s.status.slice(1)] || s.status;
        var place = [s.parish, s.municipality].filter(function (v, i, a) { return v && a.indexOf(v) === i; }).join(', ');
        var html = '<h3><a href="' + esc(root + s.pages[lang]) + '">' + esc(s.name) + '</a></h3>' +
          '<p>' + esc(place) + ' · ' + esc(s.type) + ' · ' + esc(status) + '</p>' +
          (s.weights.length ? '<p>' + s.weights.map(esc).join('; ') + '</p>' : '') +
          (s.point_hidden ? '<p><em>' + esc(s.private ? d.private : d.undecided) + '</em></p>' : '') +
          '<p><a href="' + esc(root + s.pages[lang]) + '">' + esc(d.open) + ' →</a></p>';
        L.marker([lat, lon], { icon: icon(s.point_hidden), title: s.name })
          .addTo(map).bindPopup(html, { maxWidth: 300 });
        bounds.push([lat, lon]);
      });
      if (bounds.length) map.fitBounds(bounds, { padding: [30, 30], maxZoom: 8 });
    }).catch(function (e) { console.error('Could not load the stone list', e); });
  }

  var small = document.getElementById('stone-map');
  if (small) {
    var lat = parseFloat(small.dataset.lat), lon = parseFloat(small.dataset.lon);
    var isPrivate = small.dataset.private === '1';
    var m = L.map(small, { scrollWheelZoom: false }).setView([lat, lon], isPrivate ? 9 : 12);
    tiles(m);
    L.marker([lat, lon], { icon: icon(isPrivate) }).addTo(m);
  }
})();
