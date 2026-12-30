/* viewer.js: the 3D viewer tab (its id in the code stays 'client').
   The model fills the middle of the page. Click a part of the building and it is highlighted; the sidebar then shows
   a summary of the design changes, the decisions on record and the related files for that part, with the Ask box
   at the bottom.

   Parts: every named group in the .glb is a part. Objects that share a name are one group, so in Rhino name the
   objects by group (Level 3 Slab, Core, Facade North ...). Each group has an entity node tagged "building-part" in
   the record (POST /api/model/components, see src/northstar/model3d.py); notes that mention it are linked to it by
   name, and its colour comes from the parts roll-up in /api/state (red: blocked or at risk, amber: being looked at).

   three.js is served from ./vendor (see index.html's import map), so the viewer needs no internet connection.
   Load this file before app.js: it defines window.makeViewer, which app.js calls with its own helpers. */
window.makeViewer = (h) => {
  'use strict';
  const {ui, esc, render, toast, post, askBlock, eventRow, effectsOf, FLAG, TYPE_LABEL, statusLabel, LEVEL_WORD, briefButton, refresh, gated, BASE} = h;
  let S = null, D = null;
  const COLOR = {red: 0xe07a66, amber: 0xf0c060, none: 0xe4e4e0, sel: 0x2f6bd8};
  const pretty = s => String(s || '').replace(/::/g, ' / ').replace(/_+/g, ' ').replace(/\s+/g, ' ').trim();
  const partOf = name => (S.parts || []).find(p => p.part === name);
  const selected = () => {
    if (!ui.part) return null;
    return partOf(ui.part) || {part: ui.part, title: pretty(ui.part), id: null, level: 'none', open: 0, linked: [], summary: ''};
  };
  const active = () => ui.tab === 'client' && !gated();

  /* ------------------------------------------------------------ the page */
  function page() {
    const m = S.model, p = selected();
    return `<div class="viewer">
      <div class="vw-stage">
        <div class="vw-canvas" id="vw3d"></div>
        ${m ? '' : emptyState()}
        <div class="vw-bar">
          ${m ? `<button class="btn sm" data-vw="fit">Fit view</button>` : ''}
          <button class="btn sm" data-vw="upload">${m ? 'Replace model' : 'Upload model'}</button>
          ${m ? `<span class="vw-name" title="${esc(m.name)}">${esc(m.name)}</span>` : ''}
          <span class="sep"></span>${briefButton()}
        </div>
        ${m ? `<div class="vw-key"><span><i style="background:#e07a66"></i>At risk or blocked</span><span><i style="background:#f0c060"></i>Being looked at</span><span><i style="background:#e4e4e0"></i>Nothing open</span><span><i style="background:#2f6bd8"></i>Selected</span></div>` : ''}
        ${V.msg ? `<div class="vw-msg">${esc(V.msg)}</div>` : ''}
      </div>
      <aside class="vw-side" aria-label="Details">
        <div class="vw-side-body">${p ? partPanel(p) : overviewPanel()}</div>
        <div class="vw-ask"><span class="ed-meta">${p ? `Ask about ${esc(p.title)}` : 'Ask the record'}</span>
          ${p && p.id ? askBlock(p.id, 'e.g. What changed here, and why?') : askBlock('client', 'e.g. What is still open before the next submission?')}</div>
      </aside>
    </div>`;
  }
  function emptyState() {
    return `<div class="vw-empty"><span class="ed-meta">3D viewer</span><h2>No model yet</h2>
      <ol>
        <li>In Rhino, give objects a <b>name by group</b>: Level 3 Slab, Core, Facade North, Roof. Objects with the same name become one part.</li>
        <li>Select what you want to show, then <b>File › Export Selected</b> and choose <b>glTF Binary (.glb)</b>.</li>
        <li>Upload it here. Each group becomes a part in the record, and notes that mention it are linked to it.</li>
      </ol>
      <div class="vw-empty-act"><button class="ed-cta" data-vw="upload">Upload a .glb model</button><button class="ed-link plain" data-vw="sample">or try a sample building</button></div></div>`;
  }
  const section = (title, body, note) => `<section class="vw-sec"><h3>${title}</h3>${note ? `<p class="vw-note">${note}</p>` : ''}${body}</section>`;
  const levelChip = p => `<span class="vw-level lvl-${p.level}">${esc(LEVEL_WORD[p.level] || '')}${p.open ? ` · ${p.open} open` : ''}</span>`;

  function partPanel(p) {
    const ids = new Set([p.id, ...p.linked.map(l => l.id)].filter(Boolean).map(String));
    const touches = e => ids.has(String((e.payload || {}).node_id)) || effectsOf(e.payload).some(f => ids.has(String(f.node_id)));
    const changes = [...D.events].reverse().filter(e => !/^model\.|^project\./.test(e.kind) && touches(e)).slice(0, 8);
    const open = p.linked.filter(l => l.rank);
    const decisions = p.linked.filter(l => l.type === 'decision');
    const files = p.linked.map(l => ({l, n: D.byId[l.id]})).filter(({n}) => n && (n.type === 'document' || ((n.data || {}).source && !['message', '3D model'].includes(n.data.source))));
    const row = (l, right) => `<li class="vw-row"><button data-act="sel" data-id="${esc(l.id)}" title="Show in Node Mapper"><b>${esc(l.title)}</b>${right ? `<span class="vw-r">${right}</span>` : ''}${l.reason ? `<small>${esc(l.reason)}</small>` : ''}</button></li>`;
    return `<header class="vw-head"><span class="ed-meta">Selected part</span><h2>${esc(p.title)}</h2>${levelChip(p)}
        <div class="vw-head-act">${p.id ? `<button class="ed-link" data-act="sel" data-id="${esc(p.id)}">Show in Node Mapper</button>` : '<span class="dim">Adding this part to the record…</span>'}<button class="ed-link dim" data-vw="clear">Clear</button></div></header>
      ${section('Summary of design changes',
        (open.length ? `<ul class="vw-rows">${open.map(l => row(l, `<span class="flag ${l.status === 'blocked' ? 'bad' : ''}">${esc(FLAG[l.status] || 'Open')}</span>`)).join('')}</ul>` : '')
        + (changes.length ? `<ul class="ed-rows vw-events">${changes.map(e => eventRow(e)).join('')}</ul>`
          : open.length ? '' : `<p class="vw-empty-line">No changes recorded for this part yet. Add a note that mentions “${esc(p.title)}” and it is linked here.</p>`),
        open.length ? 'Open now, then what changed, newest first.' : '')}
      ${section('Decisions on record', decisions.length ? `<ul class="vw-rows">${decisions.map(l => { const n = D.byId[l.id];
          return row(l, `<span class="${FLAG[l.status] ? 'flag' : 'dim'}">${esc(FLAG[l.status] || (n ? statusLabel(n) : l.status))}</span>`); }).join('')}</ul>` : '<p class="vw-empty-line">No decisions are linked to this part.</p>')}
      ${section('Related files', files.length ? `<ul class="vw-rows">${files.map(({l, n}) => row({...l, reason: (n.data || {}).source && n.data.source !== n.title ? n.data.source : l.reason}, `<span class="dim">${esc(TYPE_LABEL[n.type] || n.type)}</span>`)).join('')}</ul>` : '<p class="vw-empty-line">No files are linked to this part.</p>')}`;
  }

  function overviewPanel() {
    const m = S.model, inModel = new Set(V.groups.keys());
    const parts = (S.parts || []).filter(p => !V.groups.size || inModel.has(p.part));
    const recent = [...D.events].reverse().filter(e => !/^model\.parts|^project\./.test(e.kind)).slice(0, 6);
    return `<header class="vw-head"><span class="ed-meta">3D model</span><h2>${esc(m ? m.name : 'No model yet')}</h2>
        <p class="vw-note">${m ? 'Click a part of the building to see its design changes, decisions and files. Drag to orbit, right-drag to pan, scroll to zoom.' : 'Upload a model to see the building here.'}</p></header>
      ${m ? section(`Parts · ${parts.length}`, parts.length ? `<ul class="vw-parts">${parts.map(p => `<li><button data-vw="part" data-id="${esc(p.part)}"><i class="lvl-${p.level}"></i><span>${esc(p.title)}</span><small>${p.open ? `${p.open} open` : p.linked.length ? `${p.linked.length} linked` : ''}</small></button></li>`).join('')}</ul>`
        : '<p class="vw-empty-line">Reading the parts of the model…</p>') : ''}
      ${section('Recent design changes', recent.length ? `<ul class="ed-rows vw-events">${recent.map(e => eventRow(e)).join('')}</ul>` : '<p class="vw-empty-line">Nothing has changed yet.</p>')}`;
  }

  /* ------------------------------------------------------------ the 3D scene */
  const V = {T: null, loading: null, el: null, renderer: null, scene: null, camera: null, controls: null, model: null,
    groups: new Map(), meshes: [], modelAt: undefined, fetching: false, regSig: '', hover: null, raf: 0, msg: ''};

  async function libs() {
    if (V.T) return true;
    V.loading = V.loading || Promise.all([import('three'), import('./vendor/three/examples/jsm/loaders/GLTFLoader.js'),
      import('./vendor/three/examples/jsm/controls/OrbitControls.js')])
      .then(([T, G, O]) => { V.T = T; V.GLTFLoader = G.GLTFLoader; V.OrbitControls = O.OrbitControls; })
      .catch(err => { V.msg = 'The 3D viewer could not load its library (' + (err && err.message || err) + ').'; });
    await V.loading;
    return !!V.T;
  }
  function init() {
    const T = V.T;
    try { V.renderer = new T.WebGLRenderer({antialias: true}); }
    catch (e) { V.msg = 'This browser could not start 3D graphics (WebGL is off or unavailable).'; return false; }
    V.renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
    V.el.appendChild(V.renderer.domElement);
    V.scene = new T.Scene(); V.scene.background = new T.Color(0xf6f6f4);
    V.scene.add(new T.HemisphereLight(0xffffff, 0xcfcfca, 2.4));
    const sun = new T.DirectionalLight(0xffffff, 1.6); sun.position.set(1, 2, 1.4); V.scene.add(sun);
    V.camera = new T.PerspectiveCamera(40, 1, 0.1, 10000);
    V.camera.position.set(40, 30, 40);
    V.controls = new V.OrbitControls(V.camera, V.renderer.domElement);
    V.controls.enableDamping = true; V.controls.dampingFactor = 0.12;
    V.ray = new T.Raycaster();
    const el = V.renderer.domElement; let down = null;
    el.addEventListener('pointerdown', e => { down = {x: e.clientX, y: e.clientY}; });
    el.addEventListener('pointerup', e => { if (down && Math.abs(e.clientX - down.x) + Math.abs(e.clientY - down.y) < 5 && e.button === 0) pick(e); down = null; });
    el.addEventListener('pointermove', e => { if (!down) hover(e); });
    el.addEventListener('pointerleave', () => setHover(null));
    new ResizeObserver(size).observe(V.el);
    return true;
  }
  function size() {
    if (!V.renderer) return;
    const w = V.el.clientWidth || 1, hh = V.el.clientHeight || 1;
    V.renderer.setSize(w, hh, false); V.camera.aspect = w / hh; V.camera.updateProjectionMatrix();
  }
  function clearModel() {
    if (!V.model) return;
    V.scene.remove(V.model);
    V.model.traverse(o => { if (o.geometry) o.geometry.dispose(); });
    for (const g of V.groups.values()) g.mat.dispose();
    V.model = null; V.groups = new Map(); V.meshes = [];
  }
  /* The groups: under the model's root (wrappers with a single child are skipped), each child is a group named by
     its object name; an unnamed child falls back to each mesh's own name. Same name, same group. */
  function groupsOf(root) {
    const T = V.T, name = o => String((o.userData && o.userData.name) || o.name || '').trim();
    let top = root; while (top.children.length === 1 && top.children[0].children.length) top = top.children[0];
    const out = new Map(), add = (k, mesh) => { if (!out.has(k)) out.set(k, []); out.get(k).push(mesh); };
    if (top.isMesh) add(name(top) || 'Model', top);
    for (const child of top.children) {
      const key = name(child);
      child.traverse(o => { if (o.isMesh) add(key || name(o) || 'Unnamed part', o); });
    }
    const groups = new Map();
    for (const [k, meshes] of out) {
      const mat = new T.MeshStandardMaterial({color: COLOR.none, roughness: 0.85, metalness: 0, side: T.DoubleSide, transparent: true,
        polygonOffset: true, polygonOffsetFactor: 1, polygonOffsetUnits: 1});
      groups.set(k, {meshes, mat});
    }
    return groups;
  }
  async function loadModel() {
    const m = S.model;
    if (!m) { clearModel(); V.modelAt = null; return; }
    if (V.fetching || V.modelAt === m.uploaded_at) return;
    V.fetching = true; V.msg = 'Loading the model…'; render();
    try {
      const buf = await fetch(`${BASE}/api/model?v=${encodeURIComponent(m.uploaded_at || '')}`).then(r => { if (!r.ok) throw new Error('the server has no model file'); return r.arrayBuffer(); });
      const gltf = await new V.GLTFLoader().parseAsync(buf, '');
      clearModel();
      V.model = gltf.scene; V.model.updateMatrixWorld(true);
      V.groups = groupsOf(V.model);
      const edgesOk = [...V.groups.values()].reduce((a, g) => a + g.meshes.length, 0) < 4000;
      for (const [k, g] of V.groups) for (const mesh of g.meshes) {
        mesh.material = g.mat; mesh.userData.vwGroup = k; V.meshes.push(mesh);
        if (edgesOk) mesh.add(new V.T.LineSegments(new V.T.EdgesGeometry(mesh.geometry, 30), new V.T.LineBasicMaterial({color: 0x3a3a38, transparent: true, opacity: 0.35})));
      }
      V.scene.add(V.model);
      V.modelAt = m.uploaded_at; V.msg = '';
      fit(); style(); render();
      register();
    } catch (err) {
      V.modelAt = m.uploaded_at; V.msg = 'Could not open the model: ' + (err && err.message || err);
      render();
    } finally { V.fetching = false; }
  }
  /* Groups that have no part in the record yet get one, so notes can be linked to them. */
  async function register() {
    const missing = [...V.groups.keys()].filter(k => !partOf(k));
    const sig = missing.join('|');
    if (!missing.length || sig === V.regSig) return;
    V.regSig = sig;
    try { const out = await post('/api/model/components', {names: missing, by: ui.who}); if ((out.created || []).length) toast(`${out.created.length} part${out.created.length > 1 ? 's' : ''} of the model added to the record.`); await refresh(); render(); }
    catch (err) { toast('Could not add the model parts to the record: ' + err.message); }
  }
  function fit() {
    if (!V.model) return;
    const T = V.T, box = new T.Box3().setFromObject(V.model), c = box.getCenter(new T.Vector3()), s = box.getSize(new T.Vector3());
    const r = Math.max(s.x, s.y, s.z) || 1, dist = r / (2 * Math.tan(V.camera.fov * Math.PI / 360)) * 1.35;
    V.camera.near = Math.max(r / 1000, 0.01); V.camera.far = r * 100; V.camera.updateProjectionMatrix();
    V.camera.position.copy(c).add(new T.Vector3(1, 0.75, 1).normalize().multiplyScalar(dist));
    V.controls.target.copy(c); V.controls.update();
  }
  function style() {
    for (const [k, g] of V.groups) {
      const p = partOf(k), on = ui.part === k, dim = ui.part && !on;
      g.mat.color.setHex(on ? COLOR.sel : COLOR[(p && p.level) || 'none']);
      g.mat.emissive.setHex(!on && V.hover === k ? 0x222222 : 0x000000);
      g.mat.opacity = dim ? 0.22 : 1; g.mat.depthWrite = !dim;
      for (const mesh of g.meshes) for (const c of mesh.children) if (c.isLineSegments) c.material.opacity = dim ? 0.08 : 0.35;
    }
  }
  function hit(e) {
    const T = V.T, b = V.renderer.domElement.getBoundingClientRect();
    V.ray.setFromCamera(new T.Vector2((e.clientX - b.left) / b.width * 2 - 1, -((e.clientY - b.top) / b.height) * 2 + 1), V.camera);
    const x = V.ray.intersectObjects(V.meshes, false)[0];
    return x ? x.object.userData.vwGroup : null;
  }
  function pick(e) { const k = hit(e); if (k === ui.part) return; ui.part = k; render(); }
  function hover(e) { setHover(V.model ? hit(e) : null); }
  function setHover(k) {
    if (k === V.hover) return;
    V.hover = k; if (V.renderer) V.renderer.domElement.style.cursor = k ? 'pointer' : '';
    if (V.tip) { V.tip.textContent = k ? pretty((partOf(k) || {}).title || k) : ''; V.tip.style.display = k ? '' : 'none'; }
    style();
  }
  function loop() {
    cancelAnimationFrame(V.raf);
    const tick = () => { if (!V.el.isConnected || !active()) return; V.controls.update(); V.renderer.render(V.scene, V.camera); V.raf = requestAnimationFrame(tick); };
    V.raf = requestAnimationFrame(tick);
  }
  async function mount() {
    const host = document.getElementById('vw3d'); if (!host) return;
    if (!V.el) { V.el = document.createElement('div'); V.el.className = 'vw-root';
      V.tip = document.createElement('div'); V.tip.className = 'vw-tip'; V.tip.style.display = 'none'; V.el.appendChild(V.tip); }
    host.appendChild(V.el);
    if (!S.model && !V.model) return;
    if (V.failed) return;                                   // the message is already on the page; don't retry on every render
    if (!(await libs()) || (!V.renderer && !init())) { V.failed = true; render(); return; }
    size(); style(); loop();
    loadModel();
  }

  /* ------------------------------------------------------------ actions */
  async function upload(file) {
    if (!file) return;
    if (!/\.glb$/i.test(file.name)) { toast('Export the model from Rhino as glTF Binary (.glb).'); return; }
    const fd = new FormData(); fd.append('file', file, file.name); fd.append('by', ui.who);
    toast(`Uploading ${file.name}…`);
    try {
      const r = await fetch(`${BASE}/api/model`, {method: 'POST', body: fd});
      if (!r.ok) { const j = await r.json().catch(() => ({})); throw new Error(j.detail || r.statusText); }
      ui.part = null; V.regSig = ''; await refresh(); render();
    } catch (err) { toast('Upload failed: ' + err.message); }
  }
  document.addEventListener('click', async e => {
    const b = e.target.closest('[data-vw]'); if (!b) return;
    const a = b.dataset.vw;
    if (a === 'fit') fit();
    else if (a === 'clear') { ui.part = null; render(); }
    else if (a === 'part') { ui.part = b.dataset.id; render(); }
    else if (a === 'upload') { const inp = document.createElement('input'); inp.type = 'file'; inp.accept = '.glb,model/gltf-binary';
      inp.onchange = () => upload(inp.files[0]); inp.click(); }
    else if (a === 'sample') { try { const blob = await fetch('models/sample-building.glb').then(r => r.blob()); upload(new File([blob], 'sample-building.glb')); } catch (err) { toast(err.message); } }
  });

  return {sync: (s, d) => { S = s; D = d; }, page, active, afterRender: () => { if (active()) mount(); }};
};
