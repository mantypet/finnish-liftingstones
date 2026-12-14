// Maps for Väkikivien juurilla. The big map reads the stone list from the
// JSON API (api/v1/stones.json, with the build time as ?v= so a browser that saved
// an older list does not show it beside newer pages); a stone page shows one point.
(function () {
  function tiles(map) {
    L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png', {
      maxZoom: 18,
      attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>'
    }).addTo(map);
  }
  // kind: 'point' (own point), 'private' (hidden point, place centre shown) or 'uncertain'
  // (no point of its own is known, place centre shown)
  function icon(kind) {
    var size = kind === 'point' ? 16 : 24;
    return L.divIcon({ className: '', html: '<div class="stone-dot' + (kind === 'point' ? '' : ' ' + kind) + '"></div>',
      iconSize: [size, size], iconAnchor: [size / 2, size / 2], popupAnchor: [0, -size / 2] });
  }
  function esc(v) {
    return String(v == null ? '' : v).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }

  var big = document.getElementById('map');
  if (big) {
    var d = big.dataset, lang = d.lang, root = d.root, types = JSON.parse(d.types || '{}');
    var num = new Intl.NumberFormat(lang === 'fi' ? 'fi-FI' : 'en-GB', { maximumFractionDigits: 1 });
    // The weights the sources give: one value or a span ("113–116,6 kg"), or, when a weight is not a
    // plain value in kilograms, the sources' own words with repeats left out.
    var weight = function (s) {
      var w = s.weight_kg;
      if (w) return d.weight + ' ' + (w.approx ? d.weightAbout + ' ' : '') + num.format(w.min) +
        (w.max !== w.min ? '–' + num.format(w.max) : '') + ' kg';
      return s.weights.filter(function (v, i, a) { return a.indexOf(v) === i; }).join('; ');
    };
    var map = L.map(big).setView([64.5, 26.0], 5);
    tiles(map);
    fetch(d.api).then(function (r) {
      if (!r.ok) throw new Error('HTTP ' + r.status);
      return r.json();
    }).then(function (data) {
      var bounds = [], shared = {}, placed = {};
      // Several stones can share one place centre: spread them in a small ring so each can be opened.
      data.stones.forEach(function (s) {
        if (s.point && s.point.precision === 'place_centre') shared[s.point.lat + ',' + s.point.lon] = (shared[s.point.lat + ',' + s.point.lon] || 0) + 1;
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
          '<p>' + esc(place) + ' · ' + esc(types[s.type] || s.type) + ' · ' + esc(status) + '</p>' +
          (s.weights.length ? '<p>' + esc(weight(s)) + '</p>' : '') +
          (s.location_uncertain ? '<p><em>' + esc(d.uncertain.replace('{parish}', s.parish || s.centre_place || '')) + '</em></p>' :
           s.point_hidden ? '<p><em>' + esc(s.private ? d.private : d.undecided) + '</em></p>' : '') +
          '<p><a href="' + esc(root + s.pages[lang]) + '">' + esc(d.open) + ' →</a></p>';
        var kind = s.location_uncertain ? 'uncertain' : s.point_hidden ? 'private' : 'point';
        L.marker([lat, lon], { icon: icon(kind), title: s.name })
          .addTo(map).bindPopup(html, { maxWidth: 300 });
        bounds.push([lat, lon]);
      });
      if (bounds.length) map.fitBounds(bounds, { padding: [30, 30], maxZoom: 8 });
    }).catch(function (e) {
      console.error('Could not load the stone list', e);
      // Say so on the map, with the list as a way on and a button to try again.
      var box = document.createElement('div');
      box.className = 'map-error';
      box.setAttribute('role', 'alert');
      box.innerHTML = '<p>' + esc(d.error) + '</p><p><a href="' + esc(d.list) + '">' + esc(d.errorList) +
        ' →</a> <button type="button">' + esc(d.errorRetry) + '</button></p>';
      box.querySelector('button').addEventListener('click', function () { location.reload(); });
      big.appendChild(box);
    });
  }

  var small = document.getElementById('stone-map');
  if (small) {
    var lat = parseFloat(small.dataset.lat), lon = parseFloat(small.dataset.lon);
    var kind = small.dataset.kind || 'point';
    var m = L.map(small).setView([lat, lon], kind === 'point' ? 12 : 9);
    tiles(m);
    L.marker([lat, lon], { icon: icon(kind) }).addTo(m);
  }
})();
