// Map of Finnish lifting stones. Data: stones.json, generated from the stone
// database by tools/export_map.py (do not edit stones.json by hand).

const map = L.map('map').setView([64.5, 26.0], 5);

L.tileLayer('https://{s}.tile.opentopomap.org/{z}/{x}/{y}.png', {
  attribution: '© <a href="https://opentopomap.org">OpenTopoMap</a> (<a href="https://creativecommons.org/licenses/by-sa/3.0/">CC-BY-SA</a>)',
  maxZoom: 17
}).addTo(map);

const stoneIcon = L.divIcon({
  className: '',
  html: '<div class="stone-marker">🪨</div>',
  iconSize: [30, 30],
  iconAnchor: [15, 15],
  popupAnchor: [0, -15]
});

const STATUS = {
  confirmed: 'Confirmed',
  unconfirmed: 'Unconfirmed',
  unknown: 'Not checked',
  lost: 'Lost'
};

function esc(value) {
  return String(value ?? '').replace(/[&<>"']/g, c => (
    { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}

function row(label, html) {
  return html ? `<tr><td>${label}</td><td>${html}</td></tr>` : '';
}

function buildPopup(stone) {
  const place = [stone.parish, stone.municipality]
    .filter((v, i, a) => v && a.indexOf(v) === i).map(esc).join(', ');
  const weights = stone.weights.map(w => {
    const src = w.url
      ? `<a href="${esc(w.url)}" target="_blank" rel="noopener">${esc(w.source)}</a>`
      : esc(w.source);
    return `${esc(w.value)} <span class="popup-src">(${src})</span>`;
  }).join('<br>');
  return `
    <div class="popup-content">
      <h3>${esc(stone.name)}</h3>
      <table class="popup-table">
        ${row('Also', stone.other_names.map(esc).join(', '))}
        ${row('Place', place)}
        ${row('Type', esc(stone.type))}
        ${row('Status', esc(STATUS[stone.status] || stone.status))}
        ${row('Weight', weights)}
        ${row('Stories', stone.stories.map(esc).join('<br>'))}
        ${row('Sources', stone.n_sources ? String(stone.n_sources) : 'none yet')}
        ${row('TM35FIN', `N ${stone.northing.toLocaleString('fi-FI')} E ${stone.easting.toLocaleString('fi-FI')}`)}
      </table>
    </div>`;
}

fetch('stones.json')
  .then(r => r.json())
  .then(data => {
    data.stones.forEach(stone => {
      L.marker([stone.lat, stone.lon], { icon: stoneIcon })
        .addTo(map)
        .bindPopup(buildPopup(stone), { maxWidth: 320 });
    });
    document.getElementById('count').textContent = `${data.stones.length} stones`;
  })
  .catch(err => console.error('Failed to load stones.json:', err));
