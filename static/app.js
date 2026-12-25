'use strict';

const $ = (id) => document.getElementById(id);
const COMPASS = ['nord', 'nord-nord-est', 'nord-est', 'est-nord-est', 'est', 'est-sud-est', 'sud-est', 'sud-sud-est',
  'sud', 'sud-sud-ouest', 'sud-ouest', 'ouest-sud-ouest', 'ouest', 'ouest-nord-ouest', 'nord-ouest', 'nord-nord-ouest'];
const cardinal = (azimuth) => COMPASS[Math.floor((((azimuth % 360) + 360) % 360) / 22.5 + 0.5) % 16];
const elide = (before, word, vowel) => (/^[eo]/.test(word) ? vowel : before + ' ') + word;
const toward = (azimuth) => elide('au', cardinal(azimuth), "à l'");
const from = (azimuth) => elide('du', cardinal(azimuth), "de l'");
const distance = (m) => (m < 1000 ? `${Math.round(m)} m`
  : `${(m / 1000).toLocaleString('fr-FR', { maximumFractionDigits: m < 10000 ? 1 : 0 })} km`);

const wide = matchMedia('(min-width: 760px)');
const color = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
const WMTS = 'https://data.geopf.fr/wmts?SERVICE=WMTS&REQUEST=GetTile&VERSION=1.0.0&LAYER=GEOGRAPHICALGRIDSYSTEMS.PLANIGNV2'
  + '&STYLE=normal&FORMAT=image/png&TILEMATRIXSET=PM&TILEMATRIX={z}&TILEROW={y}&TILECOL={x}';

const map = new maplibregl.Map({
  container: 'map',
  style: {
    version: 8,
    sources: { ign: { type: 'raster', tiles: [WMTS], tileSize: 256, maxzoom: 18, attribution: '© IGN' } },
    layers: [{ id: 'ign', type: 'raster', source: 'ign' }],
  },
  bounds: [[-5, 42], [8.5, 51.2]],
  maxZoom: 18,
  dragRotate: false,
  pitchWithRotate: false,
  attributionControl: { compact: false },
});
map.touchZoomRotate.disableRotation();
const pin = new maplibregl.Marker({ element: Object.assign(document.createElement('div'), { className: 'pin' }) });

let view = null;      // résultat affiché
let heading = 0;      // direction lue sur l'horizon
let request = null;   // calcul en cours

// ── Fiche ────────────────────────────────────────────────────────────────
function show(part, text) {
  $('message').hidden = part === 'card';
  if (text) $('message').textContent = text;
  $('progress').hidden = part !== 'progress';
  $('card').hidden = part !== 'card';
  document.documentElement.style.setProperty('--sheet', `${$('sheet').offsetHeight}px`);
}

async function placeName(lon, lat) {
  const url = `https://data.geopf.fr/geocodage/reverse?lon=${lon}&lat=${lat}&index=parcel,address&limit=1`;
  try {
    const { features } = await (await fetch(url)).json();
    return features[0].properties.city || null;
  } catch { return null; }
}

async function measure(lon, lat) {
  request?.abort();
  const mine = request = new AbortController();
  clear();
  pin.setLngLat([lon, lat]).addTo(map);
  show('progress', 'Lecture du relief autour de ce point. Compte 10 à 30 secondes.');
  try {
    const [response, name] = await Promise.all([
      fetch(`/api/viewpoint?lon=${lon.toFixed(4)}&lat=${lat.toFixed(4)}`, { signal: mine.signal }),
      placeName(lon, lat),
    ]);
    const body = await response.json();
    if (mine !== request) return;
    if (!response.ok) {
      throw new Error(typeof body.detail === 'string' ? body.detail : 'Ce point est hors de France métropolitaine.');
    }
    display(body, name);
  } catch (error) {
    if (mine !== request || error.name === 'AbortError') return;
    show('message', error instanceof TypeError || error instanceof SyntaxError
      ? 'Le serveur ne répond pas. Vérifie ta connexion, puis touche à nouveau la carte.' : error.message);
  }
}

function display(result, name) {
  view = result;
  $('place').textContent = name || 'Point sur la carte';
  $('where').textContent = `${result.altitude_m} m d'altitude`
    + (result.moved_m > 10 ? `, vue dégagée trouvée à ${result.moved_m} m de là` : '');
  $('field').textContent = `${result.field_deg}°`;
  $('field-detail').textContent = result.field_deg === 360 ? 'tout autour'
    : result.field_deg ? `${from(result.field_from)} ${toward(result.field_from + result.field_deg)}`
      : 'aucune vue à plus de 5 km';
  $('depth').textContent = distance(result.depth_max_m);
  $('depth-detail').textContent = `au plus loin, ${toward(result.depth_max_azimuth)}`;
  $('drop').textContent = `${result.drop_m} m`;
  $('coverage').hidden = result.lidar_coverage > 0.95;
  pin.setLngLat([result.lon, result.lat]).addTo(map);

  const [west, south, east, north] = result.overlay_bounds;
  map.addSource('visible', {
    type: 'image', url: `/api/viewpoint/${result.id}/visible.png`,
    coordinates: [[west, north], [east, north], [east, south], [west, south]],
  });
  map.addLayer({ id: 'visible', type: 'raster', source: 'visible', paint: { 'raster-opacity': 0.55, 'raster-fade-duration': 0 } });
  map.addSource('ray', { type: 'geojson', data: rayLine() });
  map.addLayer({ id: 'ray', type: 'line', source: 'ray', paint: { 'line-color': color('--enamel'), 'line-width': 3 } });

  show('card');
  const sheet = $('sheet').getBoundingClientRect();
  const aside = wide.matches || innerHeight <= 480;
  const right = aside && sheet.left > innerWidth / 3;
  map.fitBounds([[west, south], [east, north]], {
    padding: aside ? { top: 20, bottom: 20, left: right ? 20 : sheet.right + 20, right: right ? sheet.width + 20 : 20 }
      : { top: 76, bottom: sheet.height + 8, left: 8, right: 8 },
  });
  setHeading(result.depth_max_azimuth);
}

function clear() {
  view = null;
  for (const id of ['ray', 'visible']) {
    if (map.getLayer(id)) map.removeLayer(id);
    if (map.getSource(id)) map.removeSource(id);
  }
}

// ── Horizon ──────────────────────────────────────────────────────────────
const canvas = $('panorama');
const at = (azimuth) => Math.round(azimuth / 360 * view.depth_m.length) % view.depth_m.length;

function rayLine() {
  const length = view.depth_m[at(heading)] / 111195;
  const angle = heading * Math.PI / 180;
  const end = [view.lon + length * Math.sin(angle) / Math.cos(view.lat * Math.PI / 180), view.lat + length * Math.cos(angle)];
  return { type: 'Feature', properties: {}, geometry: { type: 'LineString', coordinates: [[view.lon, view.lat], end] } };
}

function setHeading(azimuth) {
  heading = ((azimuth % 360) + 360) % 360;
  const depth = view.depth_m[at(heading)];
  const text = depth < view.open_depth_m
    ? `Vue arrêtée à ${distance(depth)} ${toward(heading)}` : `On voit jusqu'à ${distance(depth)} ${toward(heading)}`;
  $('reading').textContent = text;
  canvas.setAttribute('aria-valuenow', Math.round(heading));
  canvas.setAttribute('aria-valuetext', text);
  map.getSource('ray')?.setData(rayLine());
  draw();
}

function draw() {
  if (!view) return;
  const ratio = devicePixelRatio || 1;
  const width = canvas.clientWidth;
  const height = canvas.clientHeight;
  canvas.width = width * ratio;
  canvas.height = height * ratio;
  const g = canvas.getContext('2d');
  g.scale(ratio, ratio);
  const band = 24;                       // bandeau émaillé des directions
  const ground = height - band;
  const n = view.depth_m.length;
  const y = (deg) => ground - 14 - Math.min(Math.max(deg, -2), 20) * (ground - 22) / 20;

  g.fillStyle = color('--enamel-soft');
  g.fillRect(0, 0, width, ground);
  for (let i = 0; i < n; i++) {
    g.fillStyle = color(view.depth_m[i] >= view.open_depth_m ? '--open' : '--blocked');
    const top = y(view.horizon_deg[i]);
    g.fillRect(i / n * width, top, width / n + 0.6, ground - top);
  }
  g.fillStyle = color('--enamel');
  g.fillRect(0, ground, width, band);
  g.fillStyle = '#fff';
  g.font = '600 14px Overpass, sans-serif';
  g.textBaseline = 'middle';
  ['N', 'NE', 'E', 'SE', 'S', 'SO', 'O', 'NO', 'N'].forEach((label, i) => {
    g.textAlign = i === 0 ? 'left' : i === 8 ? 'right' : 'center';
    g.fillText(label, i === 0 ? 6 : i === 8 ? width - 6 : i / 8 * width, ground + band / 2 + 1);
  });
  const x = heading / 360 * width;
  g.fillStyle = color('--enamel');
  g.fillRect(x - 1.5, 0, 3, ground);
  g.beginPath();
  g.arc(x, 9, 8, 0, 7);
  g.fill();
}

const drag = (event) => {
  if (!view || (event.type === 'pointermove' && !event.buttons)) return;
  const box = canvas.getBoundingClientRect();
  setHeading(Math.min(Math.max((event.clientX - box.left) / box.width, 0), 0.9986) * 360);
};
canvas.addEventListener('pointerdown', (event) => { canvas.setPointerCapture(event.pointerId); drag(event); });
canvas.addEventListener('pointermove', drag);
canvas.addEventListener('keydown', (event) => {
  const step = { ArrowRight: 5, ArrowLeft: -5 }[event.key];
  if (!step || !view) return;
  event.preventDefault();
  setHeading(heading + step);
});
addEventListener('resize', draw);
document.fonts.ready.then(draw);

// ── Carte et recherche ───────────────────────────────────────────────────
map.on('click', (event) => {
  $('places').hidden = true;
  $('query').blur();
  if (map.getZoom() < 11) {
    map.flyTo({ center: event.lngLat, zoom: 13 });
    show('message', "Maintenant, touche l'endroit exact où tu veux te placer.");
    request?.abort();
    clear();
    pin.remove();
    return;
  }
  measure(event.lngLat.lng, event.lngLat.lat);
});

$('close').addEventListener('click', () => {
  clear();
  pin.remove();
  show('message', "Touche la carte à l'endroit où tu veux te placer.");
});

$('locate').addEventListener('click', () => navigator.geolocation.getCurrentPosition(
  ({ coords }) => {
    map.flyTo({ center: [coords.longitude, coords.latitude], zoom: 15 });
    if (!view) show('message', "Touche l'endroit exact où tu veux te placer.");
  },
  () => { if (!view) show('message', 'Position indisponible. Autorise la localisation dans ton navigateur, ou cherche un lieu.'); },
  { enableHighAccuracy: true, timeout: 10000 },
));

let typing;
async function search() {
  const query = $('query').value.trim();
  const list = $('places');
  if (query.length < 3) { list.hidden = true; return; }
  const { lng, lat } = map.getCenter();
  const near = map.getZoom() > 8 ? `&lon=${lng}&lat=${lat}` : '';
  let features = [];
  try {
    const answer = await fetch(`https://data.geopf.fr/geocodage/search?q=${encodeURIComponent(query)}&index=poi,address&limit=5${near}`);
    ({ features = [] } = await answer.json());
  } catch { /* liste vide : message ci-dessous */ }
  if (query !== $('query').value.trim()) return;
  list.replaceChildren(...features.map(({ geometry, properties }) => {
    const button = document.createElement('button');
    button.type = 'button';
    const name = properties.label || [].concat(properties.toponym || properties.name)[0];
    const city = [].concat(properties.city || [])[0];
    button.textContent = city && !name.includes(city) ? `${name}, ${city}` : name;
    button.addEventListener('click', () => {
      list.hidden = true;
      $('query').value = '';
      map.flyTo({ center: geometry.coordinates, zoom: 15 });
      if (!view) show('message', "Touche l'endroit exact où tu veux te placer.");
    });
    const item = document.createElement('li');
    item.append(button);
    return item;
  }));
  if (!features.length) {
    list.replaceChildren(Object.assign(document.createElement('li'), { textContent: 'Aucun lieu trouvé. Essaie avec le nom de la commune.' }));
  }
  list.hidden = false;
}
$('query').addEventListener('input', () => { clearTimeout(typing); typing = setTimeout(search, 300); });
$('search').addEventListener('submit', (event) => { event.preventDefault(); clearTimeout(typing); search(); });

show('message');
