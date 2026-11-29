/* Pasada rides: booking, live tracking and the live map.
 *
 * Map:        MapLibre GL JS with OpenFreeMap tiles (free, no key). OpenStreetMap data.
 * Routes:     come from Pasada's own API, which asks OSRM or OpenRouteService.
 * Animation:  map libraries only place markers; they do not move vehicles. This file makes each
 *             vehicle glide along the road between location updates and turn to face the way it
 *             is going, draws the route line in, and greys out the part already driven.
 *             Users who ask for reduced motion get instant moves instead.
 */
(() => {
  'use strict';
  const app = document.getElementById('rides-app');
  if (!app) return;
  const settings = JSON.parse(document.getElementById('map-settings').textContent);
  const reduceMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));
  const peso = (n) => '₱' + Number(n).toLocaleString('en-PH', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  const COLORS = { route: '#1d3f8f', approach: '#5b6169', done: '#a9b0b9', casing: '#ffffff' };

  // ---------- talking to the API ----------
  async function api(method, url, body) {
    const res = await fetch(url, {
      method, credentials: 'same-origin',
      headers: body === undefined ? { Accept: 'application/json' } : { 'Content-Type': 'application/json', Accept: 'application/json' },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      const err = new Error(data.error || `Request failed (${res.status})`);
      err.details = data.details || {};
      err.status = res.status;
      throw err;
    }
    return data;
  }

  // ---------- geometry (same formulas as pasada/geo.py) ----------
  const rad = (d) => (d * Math.PI) / 180;
  function distance(a, b) {
    const h = Math.sin(rad(b[1] - a[1]) / 2) ** 2 + Math.cos(rad(a[1])) * Math.cos(rad(b[1])) * Math.sin(rad(b[0] - a[0]) / 2) ** 2;
    return 2 * 6371000 * Math.asin(Math.sqrt(h));
  }
  function bearing(a, b) {
    const y = Math.sin(rad(b[0] - a[0])) * Math.cos(rad(b[1]));
    const x = Math.cos(rad(a[1])) * Math.sin(rad(b[1])) - Math.sin(rad(a[1])) * Math.cos(rad(b[1])) * Math.cos(rad(b[0] - a[0]));
    return ((Math.atan2(y, x) * 180) / Math.PI + 360) % 360;
  }

  class Path {
    constructor(coords) {
      this.coords = coords || [];
      this.cum = [0];
      for (let i = 1; i < this.coords.length; i++) this.cum.push(this.cum[i - 1] + distance(this.coords[i - 1], this.coords[i]));
    }
    get length() { return this.cum[this.cum.length - 1] || 0; }
    at(d) {
      const c = this.coords;
      if (c.length < 2) return c.length ? { lng: c[0][0], lat: c[0][1], heading: null } : null;
      d = Math.max(0, Math.min(d, this.length));
      let i = 1;
      while (i < c.length - 1 && this.cum[i] < d) i++;
      const seg = this.cum[i] - this.cum[i - 1] || 1;
      const t = (d - this.cum[i - 1]) / seg;
      return { lng: c[i - 1][0] + (c[i][0] - c[i - 1][0]) * t, lat: c[i - 1][1] + (c[i][1] - c[i - 1][1]) * t, heading: bearing(c[i - 1], c[i]) };
    }
    until(d) {
      const out = [];
      for (let i = 0; i < this.coords.length && this.cum[i] <= d; i++) out.push(this.coords[i]);
      const end = this.at(d);
      if (end) out.push([end.lng, end.lat]);
      return out;
    }
  }

  // ---------- vehicle icons: drawn from above, front pointing north ----------
  const ICONS = {
    jeepney: '<rect x="10.5" y="2.5" width="19" height="35" rx="3" fill="#eceef1" stroke="#24272c" stroke-width="1.5"/>' +
      '<rect x="12.5" y="4" width="15" height="7" rx="2" fill="#b3202a"/><rect x="12.5" y="12.5" width="15" height="22.5" rx="1.5" fill="#1d3f8f"/>' +
      '<path d="M14 16.5h12M14 21h12M14 25.5h12M14 30h12" stroke="#fff" stroke-width="1.3"/>' +
      '<rect x="7.5" y="8.5" width="3" height="2.5" rx="1" fill="#24272c"/><rect x="29.5" y="8.5" width="3" height="2.5" rx="1" fill="#24272c"/>' +
      '<circle cx="20" cy="2.8" r="1.6" fill="#f2c14e"/>',
    tricycle: '<rect x="7" y="9" width="12" height="2.4" rx="1.2" fill="#24272c"/><rect x="9.5" y="5" width="7" height="30" rx="3.5" fill="#24272c"/>' +
      '<circle cx="13" cy="19" r="3.4" fill="#f2c14e" stroke="#24272c" stroke-width="1"/>' +
      '<rect x="17.5" y="9.5" width="16" height="25" rx="4" fill="#1f6b3a" stroke="#24272c" stroke-width="1.5"/>' +
      '<rect x="19.5" y="12" width="12" height="6" rx="2" fill="#c8e6d2"/><path d="M20 24h11M20 28h11" stroke="#fff" stroke-width="1.2"/>',
    motorcycle: '<rect x="12" y="10" width="16" height="2.6" rx="1.3" fill="#24272c"/><rect x="16.5" y="4" width="7" height="32" rx="3.5" fill="#24272c"/>' +
      '<circle cx="20" cy="19" r="4.2" fill="#e8590c" stroke="#24272c" stroke-width="1"/><circle cx="20" cy="27" r="3.2" fill="#f2c14e" stroke="#24272c" stroke-width="1"/>',
    car: '<rect x="11" y="3.5" width="18" height="33" rx="6.5" fill="#f7f7f7" stroke="#24272c" stroke-width="1.5"/>' +
      '<path d="M13.5 12.5Q20 9.3 26.5 12.5L25.4 17H14.6Z" fill="#5f84bd"/><rect x="14.4" y="18" width="11.2" height="9.5" rx="1.5" fill="#d9dde3"/>' +
      '<path d="M14.6 28.5H25.4L26.4 31.6Q20 33.8 13.6 31.6Z" fill="#5f84bd"/>' +
      '<rect x="8.6" y="11" width="2.6" height="2.4" rx="1" fill="#24272c"/><rect x="28.8" y="11" width="2.6" height="2.4" rx="1" fill="#24272c"/>',
  };
  const iconSvg = (type) => `<svg viewBox="0 0 40 40" aria-hidden="true" focusable="false">${ICONS[type] || ICONS.car}</svg>`;
  $$('.vehicle-chip').forEach((chip) => { chip.innerHTML = iconSvg(chip.dataset.type); });

  // ---------- the map ----------
  function showFallback() {
    const note = $('.map-fallback');
    if (note) note.hidden = false;
    const box = $('#map');
    if (box) box.classList.add('map-failed');
  }

  function createMap() {
    return new Promise((resolve) => {
      if (!window.maplibregl || !$('#map')) { showFallback(); resolve(null); return; }
      let map;
      try {
        map = new maplibregl.Map({
          container: 'map', style: settings.style, center: settings.center, zoom: 12.6,
          dragRotate: false, pitchWithRotate: false, touchPitch: false, attributionControl: { compact: true },
        });
      } catch (err) { showFallback(); resolve(null); return; }
      map.touchZoomRotate.disableRotation();
      map.addControl(new maplibregl.NavigationControl({ showCompass: false }), 'top-right');
      const timer = setTimeout(() => { showFallback(); resolve(null); }, 15000);
      map.on('load', () => { clearTimeout(timer); resolve(map); });
    });
  }

  function addLine(map, id, color, width, dashed) {
    if (!map || map.getSource(id)) return;
    map.addSource(id, { type: 'geojson', data: lineData([]) });
    map.addLayer({ id: `${id}-casing`, type: 'line', source: id, layout: { 'line-join': 'round', 'line-cap': 'round' },
      paint: { 'line-color': COLORS.casing, 'line-width': width + 4, 'line-opacity': dashed ? 0 : 0.95 } });
    map.addLayer({ id, type: 'line', source: id, layout: { 'line-join': 'round', 'line-cap': 'round' },
      paint: { 'line-color': color, 'line-width': width, ...(dashed ? { 'line-dasharray': [1.2, 1.6] } : {}) } });
  }
  const lineData = (coords) => ({ type: 'Feature', properties: {}, geometry: { type: 'LineString', coordinates: coords.length > 1 ? coords : [] } });
  function setLine(map, id, coords) { if (map && map.getSource(id)) map.getSource(id).setData(lineData(coords)); }

  /* Draw a route in from start to end, so the eye follows the trip. */
  function drawLineIn(map, id, coords, ms = 900) {
    if (!map) return;
    if (reduceMotion || coords.length < 3) { setLine(map, id, coords); return; }
    const path = new Path(coords);
    const t0 = performance.now();
    const step = (now) => {
      const t = Math.min(1, (now - t0) / ms);
      const eased = 1 - (1 - t) ** 3;
      setLine(map, id, path.until(path.length * eased));
      if (t < 1) requestAnimationFrame(step);
    };
    requestAnimationFrame(step);
  }

  function pin(map, kind, lngLat, draggable = false) {
    if (!map) return null;
    const el = document.createElement('div');
    el.className = `pin ${kind}`;
    el.setAttribute('aria-label', kind === 'pickup' ? 'Pickup' : 'Drop-off');
    return new maplibregl.Marker({ element: el, draggable }).setLngLat(lngLat).addTo(map);
  }

  function fitTo(map, coords, padding = 70) {
    if (!map || !coords.length) return;
    const b = new maplibregl.LngLatBounds(coords[0], coords[0]);
    coords.forEach((c) => b.extend(c));
    map.fitBounds(b, { padding, maxZoom: 15.5, duration: reduceMotion ? 0 : 800 });
  }

  /* A vehicle on the map: the body turns with the road, the plate label stays level. */
  class VehicleMarker {
    constructor(map, type, label) {
      this.el = document.createElement('div');
      this.el.className = 'vehicle-marker';
      this.el.dataset.type = type;
      this.el.innerHTML = `<div class="vm-halo"></div><div class="vm-body">${iconSvg(type)}</div><span class="vm-label"></span>`;
      this.body = this.el.querySelector('.vm-body');
      this.setLabel(label);
      this.marker = map ? new maplibregl.Marker({ element: this.el, anchor: 'center' }) : null;
      this.map = map;
      this.pos = null;
      this.heading = 0;
      this.frame = null;
    }
    setLabel(text) { this.el.querySelector('.vm-label').textContent = text || ''; this.el.setAttribute('aria-label', text || 'Vehicle'); }
    setState(state) { this.el.dataset.state = state || ''; }
    remove() { cancelAnimationFrame(this.frame); if (this.marker) this.marker.remove(); }
    _place(lng, lat, heading) {
      this.pos = [lng, lat];
      if (heading !== null && heading !== undefined && !Number.isNaN(heading)) this.heading = heading;
      if (!this.marker) return;
      this.marker.setLngLat(this.pos);
      if (!this.added) { this.marker.addTo(this.map); this.added = true; }
      this.body.style.transform = `rotate(${this.heading}deg)`;
    }
    jump(lng, lat, heading) { cancelAnimationFrame(this.frame); this._place(lng, lat, heading); }
    _animate(ms, at) {
      cancelAnimationFrame(this.frame);
      if (reduceMotion || ms <= 0) { const p = at(1); this._place(p.lng, p.lat, p.heading); return; }
      const t0 = performance.now();
      const tick = (now) => {
        const t = Math.min(1, (now - t0) / ms);
        const p = at(t);
        this._place(p.lng, p.lat, p.heading);
        if (t < 1) this.frame = requestAnimationFrame(tick);
      };
      this.frame = requestAnimationFrame(tick);
    }
    /* Straight glide (used when we do not know the road). */
    glideTo(lng, lat, heading, ms) {
      if (!this.pos) { this.jump(lng, lat, heading); return; }
      const [lng0, lat0] = this.pos;
      const moved = distance(this.pos, [lng, lat]);
      if (moved > 5000) { this.jump(lng, lat, heading); return; }   // teleport, do not fly across town
      const h0 = this.heading;
      const h1 = moved > 3 ? bearing(this.pos, [lng, lat]) : (heading ?? h0);
      const turn = ((h1 - h0 + 540) % 360) - 180;                    // turn the short way round
      this._animate(ms, (t) => ({ lng: lng0 + (lng - lng0) * t, lat: lat0 + (lat - lat0) * t, heading: h0 + turn * Math.min(1, t * 3) }));
    }
    /* Follow the road: move from one distance along the path to another. */
    glideAlong(path, from, to, ms) {
      if (from === null || from === undefined || to < from || to - from > 6000) {
        const p = path.at(to); this.jump(p.lng, p.lat, p.heading); return;
      }
      this._animate(ms, (t) => path.at(from + (to - from) * t));
    }
  }

  // ---------- location sharing (drivers) ----------
  function locationSharer(button, url, onSent, onError) {
    let watchId = null;
    let lastSent = 0;
    const set = (on) => {
      button.setAttribute('aria-pressed', on ? 'true' : 'false');
      button.textContent = on ? 'Sharing my location · stop' : 'Share my location';
      button.classList.toggle('quiet', !on);
    };
    button.addEventListener('click', () => {
      if (watchId !== null) { navigator.geolocation.clearWatch(watchId); watchId = null; set(false); return; }
      if (!navigator.geolocation) { onError('This browser cannot share its location.'); return; }
      watchId = navigator.geolocation.watchPosition(async (pos) => {
        const now = Date.now();
        if (now - lastSent < 4000) return;                           // at most one update every 4 seconds
        lastSent = now;
        const c = pos.coords;
        try {
          const res = await api('POST', url, { lat: c.latitude, lng: c.longitude, heading: Number.isFinite(c.heading) ? c.heading : null });
          onSent(res, c);
        } catch (err) { onError(err.details && err.details.lat ? err.details.lat : err.message); }
      }, (err) => { onError(err.code === 1 ? 'Location permission was denied.' : 'Could not get your location.'); set(false); watchId = null; },
      { enableHighAccuracy: true, maximumAge: 2000, timeout: 15000 });
      set(true);
    });
  }

  // =====================================================================
  // Page: book a ride
  // =====================================================================
  async function bookPage() {
    const landmarks = JSON.parse(document.getElementById('landmarks-data').textContent);
    const map = await createMap();
    const state = { pickup: null, dropoff: null, quotes: [], choice: null, seq: 0 };
    const markers = {};
    addLine(map, 'route', COLORS.route, 5, false);
    const quotesBox = $('#quotes');
    const bookBtn = $('#book-button');
    const errors = (field, text) => { const el = $(`[data-error="${field}"]`); if (el) el.textContent = text || ''; };

    function setPlace(kind, place, fromInput = false) {
      state[kind] = place;
      errors(kind, '');
      if (!fromInput) $(`#${kind}-q`).value = place ? place.name : '';
      if (map) {
        if (markers[kind]) markers[kind].remove();
        markers[kind] = place ? pin(map, kind, [place.lng, place.lat], true) : null;
        if (markers[kind]) {
          markers[kind].on('dragend', () => {
            const ll = markers[kind].getLngLat();
            setPlace(kind, { name: 'Pinned location', lat: +ll.lat.toFixed(6), lng: +ll.lng.toFixed(6) });
          });
        }
      }
      refresh();
    }

    async function refresh() {
      if (!state.pickup || !state.dropoff) { renderQuotes(null); setLine(map, 'route', []); return; }
      const seq = ++state.seq;
      quotesBox.innerHTML = '<p class="muted">Finding the road route…</p>';
      try {
        const data = await api('POST', app.dataset.estimateUrl, { pickup: state.pickup, dropoff: state.dropoff, passengers: +$('#passengers').value || 1 });
        if (seq !== state.seq) return;                               // an older answer arrived late
        state.route = data.route;
        drawLineIn(map, 'route', data.route.path);
        fitTo(map, data.route.path);
        const src = { osrm: 'Road route from OpenStreetMap data (OSRM)', openrouteservice: 'Road route from OpenRouteService',
          estimate: 'Estimated straight-line route: the routing service did not answer, so distance and fare are approximate' }[data.route.source];
        $('#route-note').textContent = `${data.route.distance_km} km · ${src}.`;
        renderQuotes(data.quotes);
      } catch (err) {
        if (seq !== state.seq) return;
        Object.entries(err.details || {}).forEach(([k, v]) => errors(k, v));
        quotesBox.innerHTML = `<p class="error-text">${escapeHtml(err.message)}</p>`;
      }
    }

    function renderQuotes(quotes) {
      state.quotes = quotes || [];
      if (!quotes) {
        quotesBox.innerHTML = '<p class="muted quotes-hint">Choose a pickup and a drop-off to see fares.</p>';
        bookBtn.disabled = true; bookBtn.textContent = 'Choose a vehicle'; return;
      }
      if (!state.choice || !quotes.some((q) => q.vehicle_type === state.choice && q.available)) {
        const open = quotes.filter((q) => q.available).sort((x, y) => x.fare - y.fare);   // cheapest first
        state.choice = open.length ? open[0].vehicle_type : null;
      }
      quotesBox.innerHTML = `<fieldset class="quote-list"><legend class="sr-only">Vehicle</legend>${quotes.map((q) => `
        <label class="quote ${q.available ? '' : 'off'}">
          <input type="radio" name="vehicle" value="${q.vehicle_type}" ${q.vehicle_type === state.choice ? 'checked' : ''} ${q.available ? '' : 'disabled'}>
          <span class="quote-icon">${iconSvg(q.vehicle_type)}</span>
          <span class="quote-name">${escapeHtml(q.label)}<small>${q.available ? `${q.minutes} min · up to ${q.seats} ${q.seats > 1 ? 'passengers' : 'passenger'}` : escapeHtml(q.reason)}</small></span>
          <span class="quote-fare">${peso(q.fare)}</span>
        </label>`).join('')}</fieldset>`;
      $$('input[name="vehicle"]', quotesBox).forEach((r) => r.addEventListener('change', () => { state.choice = r.value; updateBookButton(); }));
      updateBookButton();
    }

    function updateBookButton() {
      const q = state.quotes.find((x) => x.vehicle_type === state.choice);
      bookBtn.disabled = !q;
      bookBtn.textContent = q ? `Book ${q.label.split(' (')[0].toLowerCase()} · ${peso(q.fare)}` : 'No vehicle can take this trip';
    }

    bookBtn.addEventListener('click', async () => {
      bookBtn.disabled = true;
      bookBtn.textContent = 'Booking…';
      try {
        const res = await api('POST', app.dataset.bookUrl, { pickup: state.pickup, dropoff: state.dropoff, vehicle_type: state.choice, passengers: +$('#passengers').value || 1 });
        window.location.href = app.dataset.rideUrl.replace(/0$/, String(res.booking.id));
      } catch (err) {
        Object.entries(err.details || {}).forEach(([k, v]) => errors(k, v));
        errors('vehicle_type', err.details && Object.keys(err.details).length ? '' : err.message);
        updateBookButton();
      }
    });

    // Typing a landmark name picks it; Search asks the server (landmarks, then OpenStreetMap).
    ['pickup', 'dropoff'].forEach((kind) => {
      const input = $(`#${kind}-q`);
      input.addEventListener('change', () => {
        const hit = landmarks.find((p) => p.name.toLowerCase() === input.value.trim().toLowerCase());
        if (hit) setPlace(kind, hit, true);
      });
      input.addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); search(kind); } });
    });
    $$('[data-search]').forEach((b) => b.addEventListener('click', () => search(b.dataset.search)));

    async function search(kind) {
      const q = $(`#${kind}-q`).value.trim();
      const list = $('#search-results');
      if (q.length < 3) { errors(kind, 'Type at least 3 letters, or tap the map.'); return; }
      list.hidden = false;
      list.innerHTML = '<li class="muted">Searching…</li>';
      try {
        const { places } = await api('GET', `${app.dataset.placesUrl}?q=${encodeURIComponent(q)}`);
        if (!places.length) { list.innerHTML = '<li class="muted">No place found in Pangasinan. Try another name or tap the map.</li>'; return; }
        list.innerHTML = places.map((p, i) => `<li><button type="button" class="link-button" data-i="${i}">${escapeHtml(p.name)}</button>
          <small>${p.source === 'landmark' ? 'Pasada landmark' : 'OpenStreetMap'}</small></li>`).join('');
        $$('button', list).forEach((b) => b.addEventListener('click', () => { setPlace(kind, places[+b.dataset.i]); list.hidden = true; }));
      } catch (err) { list.innerHTML = `<li class="error-text">${escapeHtml(err.message)}</li>`; }
    }

    $('#passengers').addEventListener('change', refresh);
    $('#use-location').addEventListener('click', () => {
      if (!navigator.geolocation) { errors('pickup', 'This browser cannot share its location.'); return; }
      navigator.geolocation.getCurrentPosition(
        (pos) => setPlace('pickup', { name: 'My location', lat: +pos.coords.latitude.toFixed(6), lng: +pos.coords.longitude.toFixed(6) }),
        () => errors('pickup', 'Could not get your location. Choose a place instead.'), { enableHighAccuracy: true, timeout: 10000 });
    });
    if (map) {
      map.getCanvas().style.cursor = 'crosshair';
      map.on('click', (e) => {
        const place = { name: 'Pinned location', lat: +e.lngLat.lat.toFixed(6), lng: +e.lngLat.lng.toFixed(6) };
        setPlace(!state.pickup ? 'pickup' : 'dropoff', place);
      });
    }
  }

  // =====================================================================
  // Page: one ride, tracked live
  // =====================================================================
  async function ridePage() {
    let b = JSON.parse(document.getElementById('booking-data').textContent);
    const map = await createMap();
    const role = app.dataset.role;
    const userId = +app.dataset.userId;
    const poll = (settings.poll || 3) * 1000;
    addLine(map, 'approach', COLORS.approach, 4, true);
    addLine(map, 'route', COLORS.route, 5, false);
    addLine(map, 'done', COLORS.done, 5, false);
    pin(map, 'pickup', [b.pickup.lng, b.pickup.lat]);
    pin(map, 'dropoff', [b.dropoff.lng, b.dropoff.lat]);
    let path = null;
    let lastProgress = null;
    let vehicle = null;
    let timer = null;
    let drawn = false;

    function combined(bk) {
      const approach = bk.approach_path && bk.approach_path.length > 1 ? bk.approach_path : [];
      return new Path(approach.concat(bk.route_path));
    }

    function render(bk, first) {
      const routeChanged = !path || (bk.approach_path || []).length !== (b.approach_path || []).length || first;
      b = bk;
      if (routeChanged) {
        path = combined(bk);
        setLine(map, 'approach', bk.approach_path || []);
        if (!drawn) { drawLineIn(map, 'route', bk.route_path); drawn = true; } else setLine(map, 'route', bk.route_path);
        const all = [...(bk.approach_path || []), ...bk.route_path];
        if (bk.vehicle) all.push([bk.vehicle.lng, bk.vehicle.lat]);
        if (first) fitTo(map, all);
        lastProgress = null;
      }
      // Vehicle
      if (bk.vehicle && map) {
        if (!vehicle) vehicle = new VehicleMarker(map, bk.vehicle_type, bk.vehicle.plate_no);
        vehicle.setState(bk.status === 'requested' ? 'available' : 'busy');
        if (bk.progress_m !== null && bk.progress_m !== undefined && path.length) {
          vehicle.glideAlong(path, first ? null : lastProgress, bk.progress_m, first ? 0 : poll + 250);
          setLine(map, 'done', path.until(bk.progress_m));
          lastProgress = bk.progress_m;
        } else {
          vehicle.glideTo(bk.vehicle.lng, bk.vehicle.lat, bk.vehicle.heading, first ? 0 : poll + 250);
        }
        if (!first && map && !map.getBounds().contains([bk.vehicle.lng, bk.vehicle.lat])) map.panTo([bk.vehicle.lng, bk.vehicle.lat], { duration: reduceMotion ? 0 : 900 });
      }
      renderStatus(bk);
      renderActions(bk);
    }

    function renderStatus(bk) {
      const label = bk.label.split(' (')[0];
      const left = path && bk.progress_m !== null && bk.progress_m !== undefined ? path.length - bk.progress_m : null;
      const toPickup = bk.approach_m && bk.progress_m !== null && bk.progress_m !== undefined ? bk.approach_m - bk.progress_m : null;
      const km = (m) => (m >= 1000 ? `${(m / 1000).toFixed(1)} km` : `${Math.max(0, Math.round(m / 10) * 10)} m`);
      const lines = {
        finding_driver: ['Finding a driver', `Waiting for a ${label.toLowerCase()} driver to accept. Requests close after 20 minutes.`],
        to_pickup: [`${label} ${bk.plate_no || ''} is on the way`, `${bk.driver_name || 'Your driver'}${toPickup !== null ? ` · ${km(toPickup)} from the pickup` : ''}`],
        at_pickup: ['Your driver has arrived', `Look for ${bk.plate_no || 'your vehicle'} at ${bk.pickup.name}.`],
        on_trip: [`On the way to ${bk.dropoff.name}`, left !== null ? `${km(left)} to go${bk.seconds_left ? ` · about ${Math.max(1, Math.round(bk.seconds_left / 60))} min in this demo` : ''}` : 'Enjoy the ride.'],
        done: ['You have arrived', `Pay ${peso(bk.fare)} in cash. Salamat po for riding with Pasada.`],
        cancelled: ['Ride cancelled', bk.cancel_reason || ''],
      };
      const [head, sub] = lines[bk.phase] || lines.finding_driver;
      $('#ride-headline').textContent = head;
      $('#ride-subline').textContent = sub;
      const order = ['requested', 'accepted', 'on_trip', 'completed'];
      const at = bk.status === 'cancelled' ? -1 : order.indexOf(bk.status);
      $$('#steps li').forEach((li, i) => {
        li.classList.toggle('done', at > i || bk.status === 'completed');
        li.classList.toggle('current', at === i && bk.status !== 'completed');
      });
      $('#steps').classList.toggle('cancelled', bk.status === 'cancelled');
      $('#driver-text').innerHTML = bk.driver_name ? `${escapeHtml(bk.driver_name)} · <span class="plate">${escapeHtml(bk.plate_no || '')}</span>` : 'Not yet';
      const notes = {
        simulated: `Simulated drive for class demos: the vehicle follows the route ${settings.speedup || 8}× faster than real time.`,
        gps: "Live position from the driver's phone.",
        none: bk.status === 'accepted' ? "Waiting for the driver's phone to share its location." : '',
      };
      const route = { osrm: 'Route: OpenStreetMap data via OSRM.', openrouteservice: 'Route: OpenRouteService.', estimate: 'Route: straight-line estimate.' }[bk.route_source] || '';
      $('#tracking-note').textContent = `${notes[bk.tracking] || ''} ${route}`.trim();
    }

    function renderActions(bk) {
      const mine = role === 'driver' && bk.driver_id === userId;
      const show = {
        simulate: (role === 'passenger' || role === 'admin') && bk.status === 'requested',
        cancel: (['passenger', 'admin'].includes(role) || mine) && ['requested', 'accepted'].includes(bk.status),
        accept: role === 'driver' && bk.status === 'requested' && app.dataset.vehicleType === bk.vehicle_type,
        start: mine && bk.status === 'accepted' && bk.tracking !== 'simulated',
        complete: mine && bk.status === 'on_trip' && bk.tracking !== 'simulated',
        share: mine && ['accepted', 'on_trip'].includes(bk.status),
        'driver-simulate': mine && bk.status === 'accepted' && bk.tracking !== 'simulated',
      };
      $$('#actions [data-action]').forEach((btn) => { btn.hidden = !show[btn.dataset.action]; });
    }

    async function refresh() {
      try {
        const data = await api('GET', app.dataset.bookingUrl);
        render(data.booking, false);
        $('#action-error').textContent = '';
      } catch (err) { $('#action-error').textContent = `Could not update: ${err.message}`; }
      schedule();
    }
    function schedule() {
      clearTimeout(timer);
      if (['requested', 'accepted', 'on_trip'].includes(b.status)) timer = setTimeout(refresh, poll);
    }

    $$('#actions [data-action]').forEach((btn) => {
      if (btn.dataset.action === 'share') return;
      btn.addEventListener('click', async () => {
        const action = btn.dataset.action === 'driver-simulate' ? 'simulate' : btn.dataset.action;
        if (action === 'cancel' && !window.confirm('Cancel this ride?')) return;
        btn.disabled = true;
        try {
          const data = await api('POST', `${app.dataset.actionUrl}/${action}`, {});
          render(data.booking, false);
          if (action === 'accept' || action === 'simulate') { path = null; render(data.booking, true); }
          schedule();
          $('#action-error').textContent = '';
        } catch (err) { $('#action-error').textContent = err.message; }
        btn.disabled = false;
      });
    });
    const share = $('#actions [data-action="share"]');
    if (share) {
      locationSharer(share, app.dataset.locationUrl, () => refresh(), (msg) => { $('#action-error').textContent = msg; });
    }
    render(b, true);
    schedule();
  }

  // =====================================================================
  // Page: driver console (status, location, open requests)
  // =====================================================================
  async function driverPage() {
    let v = JSON.parse(document.getElementById('vehicle-data').textContent);
    const map = await createMap();
    let me = null;
    const pickups = new Map();
    const showMe = (veh, animate) => {
      if (!map || veh.lat === null) return;
      if (!me) { me = new VehicleMarker(map, veh.vehicle_type, veh.plate_no); me.jump(veh.lng, veh.lat, veh.heading); map.jumpTo({ center: [veh.lng, veh.lat], zoom: 13.5 }); }
      else if (animate) me.glideTo(veh.lng, veh.lat, veh.heading, 1200);
      me.setState(veh.status);
    };
    showMe(v, false);

    $$('[data-status]').forEach((btn) => btn.addEventListener('click', async () => {
      try {
        const res = await api('PUT', app.dataset.statusUrl, { status: btn.dataset.status });
        v = res.vehicle;
        $$('[data-status]').forEach((b) => { const on = b.dataset.status === v.status; b.classList.toggle('quiet', !on); b.setAttribute('aria-pressed', on ? 'true' : 'false'); });
        $('#vehicle-status').textContent = v.status;
        $('#vehicle-status').className = `tag ${v.status}`;
        showMe(v, false);
        loadRequests();
      } catch (err) { $('#action-error').textContent = err.message; }
    }));
    locationSharer($('[data-action="share"]'), app.dataset.locationUrl,
      (res) => { v = res.vehicle; showMe(v, true); $('#action-error').textContent = ''; },
      (msg) => { $('#action-error').textContent = msg; });

    async function loadRequests() {
      const list = $('#requests');
      try {
        const { requests } = await api('GET', app.dataset.openUrl);
        if (v.status !== 'available') {
          list.innerHTML = `<li class="muted">${v.status === 'busy' ? 'Finish your current ride to see new requests.' : 'Set yourself to Available to see requests.'}</li>`;
        } else if (!requests.length) {
          list.innerHTML = '<li class="muted">No requests right now. This list updates by itself.</li>';
        } else {
          list.innerHTML = requests.map((r) => `<li class="request">
            <div><strong>${escapeHtml(r.pickup_name)}</strong> → ${escapeHtml(r.dropoff_name)}<br>
            <small class="muted">${r.distance_km} km · ${peso(r.fare)}${r.pickup_away_km !== undefined ? ` · pickup ${r.pickup_away_km} km away` : ''} · ${escapeHtml(r.passenger_name)}</small></div>
            <span class="request-actions"><a href="${app.dataset.rideUrl.replace(/0$/, r.id)}">View</a>
            <button type="button" class="small" data-accept="${r.id}">Accept</button></span></li>`).join('');
          $$('[data-accept]', list).forEach((btn) => btn.addEventListener('click', async () => {
            btn.disabled = true;
            try {
              await api('POST', app.dataset.acceptUrl.replace(/\/0\//, `/${btn.dataset.accept}/`), {});
              window.location.href = app.dataset.rideUrl.replace(/0$/, btn.dataset.accept);
            } catch (err) { $('#action-error').textContent = err.message; btn.disabled = false; loadRequests(); }
          }));
        }
        if (map) {
          const ids = new Set(requests.map((r) => r.id));
          pickups.forEach((m, id) => { if (!ids.has(id)) { m.remove(); pickups.delete(id); } });
        }
      } catch (err) { list.innerHTML = `<li class="error-text">${escapeHtml(err.message)}</li>`; }
    }
    loadRequests();
    setInterval(loadRequests, 5000);
  }

  // =====================================================================
  // Page: live map of every vehicle (admin, operator)
  // =====================================================================
  async function livePage() {
    const map = await createMap();
    const poll = (settings.poll || 3) * 1000;
    const markers = new Map();
    let vehicles = [];
    const shown = () => new Set($$('.type-filter input:checked').map((i) => i.value).filter((v) => v !== 'on'));
    $$('.type-filter input').forEach((i) => i.addEventListener('change', () => paint(false)));
    const offlineBox = $('#show-offline');

    function paint(animate) {
      const types = shown();
      const counts = { available: 0, busy: 0, offline: 0 };
      const perType = {};
      vehicles.forEach((v) => {
        perType[v.vehicle_type] = (perType[v.vehicle_type] || 0) + 1;
        counts[v.status] += 1;
        const hidden = !types.has(v.vehicle_type) || (v.status === 'offline' && !offlineBox.checked);
        if (hidden) { if (markers.has(v.id)) { markers.get(v.id).remove(); markers.delete(v.id); } return; }
        if (!map) return;
        let m = markers.get(v.id);
        if (!m) {
          m = new VehicleMarker(map, v.vehicle_type, v.plate_no);
          m.el.title = `${v.plate_no} · ${v.driver_name || ''} · ${v.status}`;
          if (v.booking_id) m.el.addEventListener('click', () => { window.location.href = app.dataset.rideUrl.replace(/0$/, v.booking_id); });
          markers.set(v.id, m);
          m.jump(v.lng, v.lat, v.heading);
        } else if (animate) {
          m.glideTo(v.lng, v.lat, v.heading, v.status === 'busy' ? poll + 250 : 600);
        }
        m.setState(v.status);
        m.el.classList.toggle('clickable', Boolean(v.booking_id));
      });
      Object.keys(counts).forEach((k) => { $(`#n-${k}`).textContent = counts[k]; });
      $$('[data-count]').forEach((el) => { el.textContent = perType[el.dataset.count] || 0; });
    }

    async function refresh() {
      try {
        const data = await api('GET', app.dataset.liveUrl);
        vehicles = data.vehicles;
        paint(true);
        const list = $('#active-rides');
        list.innerHTML = data.active.length ? data.active.map((r) => `<li><a href="${app.dataset.rideUrl.replace(/0$/, r.id)}">#${r.id} ${escapeHtml(r.label)}</a>
          · ${escapeHtml(r.pickup_name)} → ${escapeHtml(r.dropoff_name)} <span class="tag ${r.status}">${r.status.replace('_', ' ')}</span></li>`).join('')
          : '<li class="muted">No rides right now. Book one as a passenger (passenger01) to watch it here.</li>';
      } catch (err) { /* keep the last positions on screen and try again */ }
      setTimeout(refresh, poll);
    }
    refresh();
  }

  function escapeHtml(text) {
    return String(text ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  }

  const pages = { book: bookPage, ride: ridePage, driver: driverPage, live: livePage };
  (pages[app.dataset.page] || (() => {}))();
})();
