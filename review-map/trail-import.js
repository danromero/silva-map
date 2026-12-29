/* Review one off-trail stretch at a time. Drafts live on the server; a card never edits ONX_DATA. */
'use strict';
window.createTrailImporter = ({map, beforeOpen, redraw, allowViewOf}) => {
  const $ = id => document.getElementById(id);
  const panel = document.createElement('section');
  panel.id = 'import-panel'; panel.hidden = true; panel.setAttribute('aria-label', 'Review trails');
  panel.innerHTML = `<div id="import-bar"><button id="import-back" aria-label="Back" aria-keyshortcuts="ArrowLeft" hidden>‹</button><span id="import-count" aria-live="polite"></span><button id="import-close" aria-label="Close">×</button></div>
    <p id="import-message" role="status" aria-live="polite"></p>
    <div id="import-home"><label class="import-drop" for="import-file">Choose a GPX or KML file<input id="import-file" type="file" accept=".gpx,.kml,application/gpx+xml,application/vnd.google-earth.kml+xml"></label><div id="import-hikes"></div><div id="import-drafts"></div><button id="import-undo-last" hidden></button><div id="import-output-status"></div></div>
    <div id="import-card" hidden><p id="import-detail"></p><label class="sr-only" for="import-name">Trail name</label><input id="import-name" maxlength="100" autocomplete="off"><p id="import-outside" hidden>Outside the map area</p>
      <div id="import-answers"><button data-decision="cleared" aria-keyshortcuts="C">Cleared</button><button data-decision="potential" aria-keyshortcuts="P">Potential</button><button data-decision="skip" aria-keyshortcuts="S">Skip</button></div></div>
    <div id="import-done" hidden><p id="import-total"></p><p id="import-mix"></p><button id="import-publish">Add to map</button></div>`;
  document.querySelector('.workspace main').append(panel);

  let open = false, busy = false, draft = null, index = 0, token = null, last = null, available = false, opening = null, outputTimer = null;
  const overlay = L.featureGroup().addTo(map), ends = L.featureGroup().addTo(map);
  map.createPane('import-preview'); map.getPane('import-preview').style.zIndex = 475;
  map.createPane('import-ends'); map.getPane('import-ends').style.zIndex = 620;
  const renderer = L.svg({pane: 'import-preview'});
  const BLUE = '#287bb5', MIN_DRAG_PX = 24;
  const reduceMotion = window.matchMedia('(prefers-reduced-motion: reduce)');
  const miles = n => (n / 1609.344).toFixed(2) + ' mi';
  const latlngs = coords => coords.map(c => L.latLng(c[1], c[0]));
  const kept = part => part.decision === 'cleared' || part.decision === 'potential';
  const cards = () => draft ? draft.parts.filter(p => !p.duplicate) : [];
  const current = () => cards()[index];
  const note = (text, error = false) => { $('import-message').textContent = text; $('import-message').setAttribute('role', error ? 'alert' : 'status'); };

  async function request(path, body) {
    if (!token) {
      const response = await fetch('/api/map-state', {cache: 'no-store'}), state = await response.json();
      if (!response.ok || state.trail_import !== 1) throw Error('Restart the map with launch-map.command to import trails.');
      token = state.layout_token;
    }
    const response = await fetch(path, body ? {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({...body, layout_token: token})} : {cache: 'no-store'});
    const value = await response.json();
    if (!response.ok) throw Error(value.error || 'Could not save. Your draft is kept.');
    return value;
  }
  function remember() { try { if (draft?.status === 'draft') localStorage.setItem((window.MAP_PROPERTY?.prefix||'silva')+'-import-draft', draft.id); else localStorage.removeItem((window.MAP_PROPERTY?.prefix||'silva')+'-import-draft'); } catch {} }
  function clearLayers() { overlay.clearLayers(); ends.clearLayers(); }

  // Everything on the map is drawn from the server's latest answer, so a card can't show something that won't be saved.
  function frame() {
    const part = current();
    const lines = part ? [part.full] : cards().filter(kept).map(p => p.geometry.coordinates);
    if (!open || !lines.length) return;
    const bounds = L.latLngBounds(lines.flatMap(latlngs));
    allowViewOf?.(bounds);
    const wide = innerWidth > 700, sheet = wide ? 0 : panel.offsetHeight;
    map.fitBounds(bounds, {paddingTopLeft: wide ? [352, 48] : [32, 32], paddingBottomRight: [48, 48 + sheet], maxZoom: 18, animate: !reduceMotion.matches, duration: .25});
  }
  function line(coords, style) { return L.polyline(latlngs(coords), {pane: 'import-preview', renderer, interactive: false, lineCap: 'round', lineJoin: 'round', ...style}).addTo(overlay); }
  function draw() {
    clearLayers();
    if (!open || !draft) return;
    const part = current();
    for (const other of cards()) if (other !== part && kept(other)) line(other.geometry.coordinates, {color: BLUE, weight: 2.5, opacity: .9, dashArray: other.decision === 'potential' ? '2 6' : null});
    if (!part) return;
    line(part.full, {color: BLUE, weight: 2, opacity: .45, dashArray: '2 5'});
    const stretch = line(part.geometry.coordinates, {color: BLUE, weight: 6, opacity: 1});
    dot(part, 0, stretch); dot(part, -1, stretch);
  }
  // Each end joins a trail or stays free. Click switches it; dragging slides it along the recording to trim.
  function dot(part, endpoint, stretch) {
    const coords = part.geometry.coordinates, at = endpoint === 0 ? coords[0] : coords.at(-1), far = endpoint === 0 ? coords.at(-1) : coords[0];
    const proposal = draft.proposals.find(p => p.feature_id === part.id && p.endpoint === endpoint);
    const target = proposal && (proposal.options.find(o => o.target_id === proposal.chosen) || proposal.options[0]);
    const joined = !!proposal?.chosen;
    const marker = L.marker([at[1], at[0]], {pane: 'import-ends', draggable: true, autoPan: false, title: joined ? 'Joins ' + target.target_name : target ? 'Join ' + target.target_name : 'Free end',
      icon: L.divIcon({className: 'import-end' + (joined ? ' joined' : ''), iconSize: [16, 16]})}).addTo(ends);
    marker.on('click', () => {
      if (!proposal || busy) return;
      edit('connection', {proposal_id: proposal.id, target_id: joined ? 'none' : target.target_id});
    });
    const path = () => part.full.map(c => map.latLngToLayerPoint([c[1], c[0]]));
    function nearest(points, p) {
      let best = null, along = 0;
      for (let i = 1; i < points.length; i++) {
        const q = L.LineUtil.closestPointOnSegment(p, points[i - 1], points[i]), d = p.distanceTo(q);
        if (!best || d < best.d) best = {d, q, along: along + points[i - 1].distanceTo(q)};
        along += points[i - 1].distanceTo(points[i]);
      }
      return best;
    }
    function between(points, from, to) {
      const out = []; let along = 0;
      const on = (a, b, t) => a.add(b.subtract(a).multiplyBy(t));
      for (let i = 1; i < points.length; i++) {
        const length = points[i - 1].distanceTo(points[i]), end = along + length;
        if (end >= from && along <= to && length > 0) {
          if (!out.length) out.push(on(points[i - 1], points[i], Math.max(0, (from - along) / length)));
          out.push(on(points[i - 1], points[i], Math.min(1, (to - along) / length)));
        }
        along = end;
      }
      return out.map(p => map.layerPointToLatLng(p));
    }
    let good = marker.getLatLng();
    marker.on('drag', event => {
      const points = path(), hit = nearest(points, map.latLngToLayerPoint(event.latlng)), other = nearest(points, map.latLngToLayerPoint([far[1], far[0]]));
      const [from, to] = endpoint === 0 ? [hit.along, other.along] : [other.along, hit.along];
      if (to - from >= MIN_DRAG_PX) { good = map.layerPointToLatLng(hit.q); stretch.setLatLngs(between(points, from, to)); }
      marker.setLatLng(good);
    });
    marker.on('dragend', () => edit('trim', {feature_id: part.id, endpoint, coordinate: [good.lng, good.lat]}));
  }

  function render() {
    const started = !!draft, part = current(), count = cards().length, done = started && index >= count;
    $('import-home').hidden = started; $('import-card').hidden = !part; $('import-done').hidden = !done;
    $('import-back').hidden = !started || index === 0;
    $('import-count').textContent = part ? `${index + 1} of ${count}` : '';
    if (part) {
      const day = part.recorded ? new Date(part.recorded).toLocaleDateString(undefined, {month: 'short', day: 'numeric'}) : '';
      $('import-detail').textContent = miles(part.length_m) + (day ? ' · ' + day : '');
      $('import-name').value = part.name;
      $('import-outside').hidden = !part.outside;
      for (const button of document.querySelectorAll('[data-decision]')) button.setAttribute('aria-pressed', String(button.dataset.decision === part.decision));
    }
    if (done) {
      const keeping = cards().filter(kept), cleared = keeping.filter(p => p.decision === 'cleared').length, potential = keeping.length - cleared;
      $('import-total').textContent = keeping.length ? `${keeping.length} trail${keeping.length === 1 ? '' : 's'} · ${miles(draft.total_m)}` : 'Nothing to add';
      $('import-mix').textContent = [cleared && `${cleared} cleared`, potential && `${potential} potential`].filter(Boolean).join(' · ');
      $('import-publish').textContent = keeping.length ? 'Add to map' : 'Done';
    }
  }
  function go(next, reframe = true) { index = Math.max(0, Math.min(next, cards().length)); render(); draw(); if (reframe) frame(); }
  function firstOpen() { const i = cards().findIndex(p => !p.decision); return i < 0 ? cards().length : i; }

  async function edit(action, extra = {}) {
    if (!draft || busy) return false;
    busy = true;
    try { draft = await request('/api/import-edit', {id: draft.id, version: draft.version, action, ...extra}); remember(); note(''); return true; }
    catch (error) { note(error.message, true); return false; }
    finally { busy = false; render(); draw(); }
  }
  async function rebaseIfStale() { if (draft?.stale) await edit('rebase'); }
  async function savedName() {
    const part = current(), name = $('import-name').value.trim();
    if (part && name && name !== part.name) await edit('rename', {feature_id: part.id, name});
  }
  async function decide(decision) {
    const part = current();
    if (!part || busy) return;
    if (await edit('decide', {feature_id: part.id, decision, name: $('import-name').value.trim() || part.name})) go(index + 1);
  }
  async function back() { if (index === 0 || busy) return; await savedName(); go(index - 1); }

  async function resume(id) {
    if (busy) return;
    busy = true; note('Opening…');
    try {
      draft = await request('/api/import-draft?id=' + encodeURIComponent(id));
      if (draft.status !== 'draft') { draft = null; throw Error('This draft has already been added or discarded.'); }
      remember(); note('');
    } catch (error) { note(error.message, true); }
    finally { busy = false; }
    await rebaseIfStale();
    if (draft) go(firstOpen());
  }
  async function discard(id, version) {
    try { await request('/api/import-edit', {id, version, action: 'discard'}); await home(); } catch (error) { note(error.message, true); }
  }
  async function listHikes() {
    let hikes = [];
    try { hikes = (await request('/api/synced-hikes')).hikes; } catch {}
    $('import-hikes').replaceChildren(...hikes.map(hike => {
      const row = document.createElement('button');
      row.textContent = `${hike.name} · ${miles(hike.distance_m)}`; row.setAttribute('aria-label', `Review ${hike.name}`);
      row.onclick = () => reviewHike(hike.id);
      return row;
    }));
  }
  async function reviewHike(id) {
    if (!available || busy) return;
    if (draft) { note('Close this review before choosing another.'); return; }
    busy = true; note('Reading…');
    try { draft = await request('/api/import-hike', {id, base_revision: window.MAP_CONFIG.revision}); remember(); note(''); }
    catch (error) { note(error.message, true); listHikes(); }
    finally { busy = false; }
    if (draft) { go(0); if (draft.remembered_skips) note(`${draft.remembered_skips} skipped before ${draft.remembered_skips === 1 ? 'isn’t' : 'aren’t'} shown.`); }
  }
  async function home() {
    if (location.protocol === 'file:') { available = false; note('Open with launch-map.command to import and save trails.'); return; }
    try {
      const result = await request('/api/import-state');
      available = true; last = result.last_import;
      $('import-drafts').replaceChildren();
      for (const d of result.drafts) {
        const row = document.createElement('div'); row.className = 'import-draft';
        const reopen = document.createElement('button'); reopen.textContent = 'Resume ' + d.filename; reopen.onclick = () => resume(d.id);
        const remove = document.createElement('button'); remove.textContent = 'Discard'; remove.setAttribute('aria-label', 'Discard ' + d.filename); remove.onclick = () => discard(d.id, d.version);
        row.append(reopen, remove); $('import-drafts').append(row);
      }
      $('import-undo-last').hidden = !last?.can_undo;
      $('import-undo-last').textContent = ({removal: 'Undo last removal', combine: 'Undo combine', split: 'Undo break', status: 'Undo mark cleared'})[last?.kind] || 'Undo last import';
      showOutputs(result.exports, last);
      listHikes();
      $('import-file').disabled = false;
    } catch (error) { available = false; note(error.message, true); $('import-file').disabled = true; }
  }
  function showOutputs(exports, lastImport) {
    clearTimeout(outputTimer);
    const status = $('import-output-status'), line = document.createElement('p');
    status.replaceChildren(); line.className = 'import-note';
    const building = ['pending', 'running'].includes(exports?.status);
    line.textContent = exports?.status === 'failed' ? 'Map saved. Exports could not finish.' : building ? 'Map saved. Exports are building…' : 'Exports are up to date.';
    status.append(line);
    if (exports?.status === 'failed') {
      const retry = document.createElement('button'); retry.textContent = 'Retry exports';
      retry.onclick = async () => { try { await request('/api/outputs-retry', {}); pollOutputs(); } catch (error) { note(error.message, true); } };
      status.append(retry);
    }
    if (lastImport?.result.illustration_candidate) {
      const a = document.createElement('a'); a.textContent = 'Review illustrated candidate';
      a.href = '/import-illustration/' + lastImport.result.illustration_candidate.split('artwork/illustrated-builds/')[1]; a.target = '_blank'; a.rel = 'noopener';
      status.append(a);
    }
    if (building) outputTimer = setTimeout(pollOutputs, 1000);
  }
  async function pollOutputs() {
    if (!open || draft) return;
    try { const result = await request('/api/import-state'); last = result.last_import; showOutputs(result.exports, last); } catch { outputTimer = setTimeout(pollOutputs, 3000); }
  }
  async function openPanel() {
    if (open) { if (opening) await opening; return; }
    beforeOpen(); open = true; panel.hidden = false;
    document.body.classList.add('import-open'); $('import-button').setAttribute('aria-expanded', 'true');
    redraw(); setTimeout(() => map.invalidateSize({pan: false}), 0);
    opening = home(); await opening; opening = null; render(); draw();
  }
  async function close() {
    if (busy) return;
    await savedName();
    remember(); open = false; draft = null; index = 0; panel.hidden = true;
    document.body.classList.remove('import-open'); $('import-button').setAttribute('aria-expanded', 'false');
    clearLayers(); allowViewOf?.(null); redraw(); setTimeout(() => map.invalidateSize({pan: false}), 0);
  }
  async function upload(file) {
    await openPanel();
    if (!available || busy) return;
    if (file.size > 4 * 1024 * 1024) { note('Choose a GPX or KML file up to 4 MB.', true); return; }
    if (draft) { note('Close this review before choosing another file.'); return; }
    busy = true; note('Reading…');
    try {
      const bytes = new Uint8Array(await file.arrayBuffer()); let binary = '';
      for (let i = 0; i < bytes.length; i += 8192) binary += String.fromCharCode(...bytes.subarray(i, i + 8192));
      draft = await request('/api/import', {filename: file.name, data: btoa(binary), base_revision: window.MAP_CONFIG.revision});
      remember(); note('');
    } catch (error) { note(error.message, true); }
    finally { busy = false; $('import-file').value = ''; }
    if (draft) go(0);
  }
  function saved(message) { try { sessionStorage.setItem((window.MAP_PROPERTY?.prefix||'silva')+'-import-result', JSON.stringify({message})); } catch {} location.reload(); }
  async function publish(undo = false) {
    if (busy) return;
    if (!undo && !cards().some(kept)) { await edit('discard'); draft = null; remember(); render(); draw(); await home(); note(''); return; }
    busy = true; note(undo ? 'Restoring the previous map…' : 'Saving…');
    try {
      const result = await request(undo ? '/api/import-undo' : '/api/import-publish', undo ? {job_id: last.id, base_revision: window.MAP_CONFIG.revision} : {id: draft.id, version: draft.version, review_hash: draft.review_hash});
      draft = null; remember(); saved(undo ? 'Undone.' : `Trails saved to ${result.revision}.`);
    } catch (error) { busy = false; note(error.message, true); render(); }
  }
  // One-step map edits from elsewhere in the app land here so they all end with the same message and undo.
  async function mapEdit(path, body, done) {
    try { const result = await request(path, {...body, base_revision: window.MAP_CONFIG.revision}); saved(`${done} Saved to ${result.revision}.`); return null; }
    catch (error) { return error.message; }
  }

  $('import-button').onclick = async () => {
    if (open) { await close(); return; }
    await openPanel();
    let id; try { id = localStorage.getItem((window.MAP_PROPERTY?.prefix||'silva')+'-import-draft'); } catch {}
    if (id && !draft) await resume(id);
  };
  $('import-close').onclick = close; $('import-back').onclick = back;
  $('import-file').onchange = () => { const file = $('import-file').files[0]; if (file) upload(file); };
  for (const button of document.querySelectorAll('[data-decision]')) button.onclick = () => decide(button.dataset.decision);
  $('import-publish').onclick = () => publish(); $('import-undo-last').onclick = () => publish(true);
  document.addEventListener('dragover', e => { if (e.dataTransfer?.types.includes('Files')) { e.preventDefault(); document.body.classList.add('import-dragging'); } });
  document.addEventListener('dragleave', e => { if (!e.relatedTarget) document.body.classList.remove('import-dragging'); });
  document.addEventListener('drop', e => { document.body.classList.remove('import-dragging'); if (e.dataTransfer?.files.length) { e.preventDefault(); upload(e.dataTransfer.files[0]); } });
  document.addEventListener('keydown', e => {
    if (!open || e.metaKey || e.ctrlKey || e.altKey) return;
    const typing = e.target.matches?.('input,textarea,select');
    if (e.key === 'Escape') { if (typing) e.target.blur(); else close(); return; }
    if (typing) { if (e.key === 'Enter' && e.target.id === 'import-name') e.target.blur(); return; }
    if (e.key === 'ArrowLeft' && draft) { e.preventDefault(); back(); return; }
    const decision = {c: 'cleared', p: 'potential', s: 'skip'}[e.key.toLowerCase()];
    if (decision && current()) { e.preventDefault(); decide(decision); }
  });
  window.matchMedia('(prefers-color-scheme: dark)').addEventListener('change', draw);
  window.addEventListener('resize', () => { if (open && draft) frame(); });
  try {
    const result = JSON.parse(sessionStorage.getItem((window.MAP_PROPERTY?.prefix||'silva')+'-import-result'));
    if (result) { sessionStorage.removeItem((window.MAP_PROPERTY?.prefix||'silva')+'-import-result'); openPanel().then(() => note(result.message)); }
  } catch {}
  return {isOpen: () => open, close, draw, mapEdit};
};
