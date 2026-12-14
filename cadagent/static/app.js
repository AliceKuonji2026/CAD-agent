import * as THREE from 'three';
import { OrbitControls } from '/static/vendor/three/OrbitControls.js';
import { GLTFLoader } from '/static/vendor/three/GLTFLoader.js';
import { STLLoader } from '/static/vendor/three/STLLoader.js';

const state = {
  sessionId: null,
  snapshot: null,
  selectedPartId: '__all__',
  compareMode: false,
  wireframe: false,
  measureMode: false,
  measurePoints: [],
  busy: false,
  config: null,
};

const el = (id) => document.getElementById(id);

// ---------------------------------------------------------------------------
// Three.js Viewport Controller
// ---------------------------------------------------------------------------
class CadViewport {
  constructor(container, { interactive = true } = {}) {
    this.container = container;
    this.interactive = interactive;
    this.scene = new THREE.Scene();
    this.camera = new THREE.PerspectiveCamera(42, 1, 0.1, 10000);
    this.camera.position.set(160, 140, 160);
    this.camera.up.set(0, 0, 1);

    this.renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
    this.renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    this.renderer.localClippingEnabled = true;
    this.renderer.outputColorSpace = THREE.SRGBColorSpace;
    container.appendChild(this.renderer.domElement);

    this.controls = new OrbitControls(this.camera, this.renderer.domElement);
    this.controls.enableDamping = true;
    this.controls.dampingFactor = 0.08;

    // 3-point CAD studio lighting
    this.scene.add(new THREE.HemisphereLight(0xffffff, 0x94a3b8, 1.1));
    const key = new THREE.DirectionalLight(0xffffff, 1.35);
    key.position.set(180, -140, 260);
    this.scene.add(key);
    const fill = new THREE.DirectionalLight(0xdbeafe, 0.65);
    fill.position.set(-180, 180, 100);
    this.scene.add(fill);
    const rim = new THREE.DirectionalLight(0xffffff, 0.45);
    rim.position.set(0, 220, -140);
    this.scene.add(rim);

    // XY ground grid (Z-up)
    const grid = new THREE.GridHelper(300, 30, 0xcbd5e1, 0xe2e8f0);
    grid.rotation.x = Math.PI / 2;
    this.scene.add(grid);
    this.scene.add(new THREE.AxesHelper(35));

    this.modelRoot = new THREE.Group();
    this.scene.add(this.modelRoot);

    this.measureGroup = new THREE.Group();
    this.scene.add(this.measureGroup);

    this.clipPlane = new THREE.Plane(new THREE.Vector3(0, 0, -1), 1000);
    this.clipActive = false;

    this.partMeshes = [];
    this.modelBox = new THREE.Box3();
    this.explodeFactor = 0;

    this.gltfLoader = new GLTFLoader();
    this.stlLoader = new STLLoader();
    this.raycaster = new THREE.Raycaster();

    this._resizeObserver = new ResizeObserver(() => this.resize());
    this._resizeObserver.observe(container);
    this.resize();
    this._animate();
  }

  resize() {
    const w = Math.max(10, this.container.clientWidth);
    const h = Math.max(10, this.container.clientHeight);
    this.camera.aspect = w / h;
    this.camera.updateProjectionMatrix();
    this.renderer.setSize(w, h);
  }

  _animate() {
    requestAnimationFrame(() => this._animate());
    this.controls.update();
    this.renderer.render(this.scene, this.camera);
  }

  clearModel() {
    while (this.modelRoot.children.length) {
      const child = this.modelRoot.children[0];
      this.modelRoot.remove(child);
    }
    this.partMeshes = [];
    this.modelBox.makeEmpty();
    this.clearMeasure();
  }

  async loadUrl(url, fitCamera = true) {
    this.clearModel();
    if (!url) return;
    const cacheUrl = url + (url.includes('?') ? '&' : '?') + 't=' + Date.now();
    if (url.toLowerCase().endsWith('.glb')) {
      const gltf = await new Promise((resolve, reject) =>
        this.gltfLoader.load(cacheUrl, resolve, undefined, reject)
      );
      this.modelRoot.add(gltf.scene);
      gltf.scene.traverse((obj) => {
        if (obj.isMesh) {
          this._prepareMesh(obj, obj.name || obj.parent?.name || 'part');
        }
      });
    } else {
      const geom = await new Promise((resolve, reject) =>
        this.stlLoader.load(cacheUrl, resolve, undefined, reject)
      );
      geom.computeVertexNormals();
      const mat = new THREE.MeshStandardMaterial({
        color: 0xb0bed0,
        metalness: 0.25,
        roughness: 0.42,
        side: THREE.DoubleSide,
      });
      const mesh = new THREE.Mesh(geom, mat);
      mesh.name = '__all__';
      this.modelRoot.add(mesh);
      this._prepareMesh(mesh, '__all__');
    }

    this.modelBox.setFromObject(this.modelRoot);
    const center = new THREE.Vector3();
    this.modelBox.getCenter(center);

    for (const item of this.partMeshes) {
      const b = new THREE.Box3().setFromObject(item.mesh);
      const c = new THREE.Vector3();
      b.getCenter(c);
      const dir = c.clone().sub(center);
      if (dir.lengthSq() < 1e-4) dir.set(0, 0, 1);
      else dir.normalize();
      item.explodeDir = dir;
      item.basePos = item.mesh.position.clone();
    }

    this.applyHighlight(state.selectedPartId);
    this.applyWireframe(state.wireframe);
    this.applyExplode(this.explodeFactor);
    if (fitCamera) this.setView('iso');
  }

  _prepareMesh(mesh, partId) {
    const mat = mesh.material.clone();
    mat.side = THREE.DoubleSide;
    mat.transparent = false;
    mat.opacity = 1.0;
    if (this.clipActive) mat.clippingPlanes = [this.clipPlane];
    mesh.material = mat;

    const baseColor = mat.color ? mat.color.clone() : new THREE.Color(0xb0bed0);
    const edges = new THREE.LineSegments(
      new THREE.EdgesGeometry(mesh.geometry, 28),
      new THREE.LineBasicMaterial({ color: 0x1e293b, transparent: true, opacity: 0.35 })
    );
    edges.visible = state.wireframe;
    mesh.add(edges);

    this.partMeshes.push({
      partId,
      mesh,
      edges,
      baseColor,
      explodeDir: new THREE.Vector3(0, 0, 1),
      basePos: mesh.position.clone(),
    });
  }

  applyHighlight(selectedId) {
    for (const item of this.partMeshes) {
      const mat = item.mesh.material;
      if (!selectedId || selectedId === '__all__' || this.partMeshes.length <= 1) {
        mat.color.copy(item.baseColor);
        mat.emissive.setHex(0x000000);
        mat.transparent = false;
        mat.opacity = 1.0;
      } else if (item.partId === selectedId) {
        mat.color.setHex(0x2563eb);
        mat.emissive.setHex(0x0f295c);
        mat.transparent = false;
        mat.opacity = 1.0;
      } else {
        mat.color.setHex(0xcbd5e1);
        mat.emissive.setHex(0x000000);
        mat.transparent = true;
        mat.opacity = 0.25;
      }
      mat.needsUpdate = true;
    }
  }

  applyWireframe(enabled) {
    for (const item of this.partMeshes) {
      item.edges.visible = enabled;
    }
  }

  applyExplode(percent) {
    this.explodeFactor = percent;
    if (this.modelBox.isEmpty()) return;
    const size = new THREE.Vector3();
    this.modelBox.getSize(size);
    const span = Math.max(size.length(), 20);
    const dist = (percent / 100) * span * 0.65;
    for (const item of this.partMeshes) {
      item.mesh.position.copy(item.basePos).addScaledVector(item.explodeDir, dist);
    }
  }

  setClip(enabled, axis, ratio) {
    this.clipActive = enabled;
    const normal = new THREE.Vector3(
      axis === 'x' ? -1 : 0,
      axis === 'y' ? -1 : 0,
      axis === 'z' ? -1 : 0
    );
    let constant = 1000;
    if (!this.modelBox.isEmpty()) {
      const min = this.modelBox.min[axis];
      const max = this.modelBox.max[axis];
      const t = (ratio + 100) / 200; // 0..1
      const pos = min + (max - min) * t;
      constant = pos;
    }
    this.clipPlane.set(normal, constant);
    for (const item of this.partMeshes) {
      item.mesh.material.clippingPlanes = enabled ? [this.clipPlane] : [];
      item.mesh.material.needsUpdate = true;
    }
  }

  setView(kind) {
    if (this.modelBox.isEmpty()) return;
    const center = new THREE.Vector3();
    const size = new THREE.Vector3();
    this.modelBox.getCenter(center);
    this.modelBox.getSize(size);
    const dist = Math.max(size.length() * 1.35, 60);

    const offsets = {
      iso: new THREE.Vector3(0.75, -0.85, 0.72),
      front: new THREE.Vector3(0, -1, 0.05),
      top: new THREE.Vector3(0, -0.01, 1),
      right: new THREE.Vector3(1, 0, 0.05),
      fit: new THREE.Vector3(0.75, -0.85, 0.72),
    };
    const dir = (offsets[kind] || offsets.iso).clone().normalize();
    this.camera.position.copy(center).addScaledVector(dir, dist);
    this.controls.target.copy(center);
    this.controls.update();
  }

  pickPoint(clientX, clientY) {
    const rect = this.renderer.domElement.getBoundingClientRect();
    const ndc = new THREE.Vector2(
      ((clientX - rect.left) / rect.width) * 2 - 1,
      -((clientY - rect.top) / rect.height) * 2 + 1
    );
    this.raycaster.setFromCamera(ndc, this.camera);
    const meshes = this.partMeshes.map((p) => p.mesh);
    const hits = this.raycaster.intersectObjects(meshes, false);
    return hits.length ? hits[0].point.clone() : null;
  }

  clearMeasure() {
    while (this.measureGroup.children.length) {
      this.measureGroup.remove(this.measureGroup.children[0]);
    }
  }

  drawMeasure(pts) {
    this.clearMeasure();
    for (const p of pts) {
      const dot = new THREE.Mesh(
        new THREE.SphereGeometry(1.4, 16, 16),
        new THREE.MeshBasicMaterial({ color: 0xf97316 })
      );
      dot.position.copy(p);
      this.measureGroup.add(dot);
    }
    if (pts.length === 2) {
      const geo = new THREE.BufferGeometry().setFromPoints(pts);
      const line = new THREE.Line(geo, new THREE.LineBasicMaterial({ color: 0xf97316 }));
      this.measureGroup.add(line);
    }
  }
}

const mainView = new CadViewport(el('mainBox'));
const prevView = new CadViewport(el('prevBox'));

// ---------------------------------------------------------------------------
// UI Rendering & API Wiring
// ---------------------------------------------------------------------------
function setBusy(flag) {
  state.busy = flag;
  el('busyIndicator').style.display = flag ? 'inline-flex' : 'none';
  el('sendBtn').disabled = flag;
}

function appendChat(role, text, isErr = false) {
  const box = el('chatMessages');
  const div = document.createElement('div');
  div.className = `msg ${role}${isErr ? ' err' : ''}`;
  div.textContent = text;
  box.appendChild(div);
  box.scrollTop = box.scrollHeight;
}

function renderSnapshot(snap, { fitCamera = true } = {}) {
  state.snapshot = snap;
  state.sessionId = snap.session_id;

  // Topbar status
  const ver = snap.version || 0;
  el('versionPill').textContent = `v${ver} · 修复 ${snap.repair_count || 0} 次`;
  el('statusText').textContent = `${snap.plan?.part || '未命名'} · ${snap.status}`;

  const llmPill = el('modelBtn');
  if (snap.llm?.using_mock) {
    llmPill.className = 'pill btn-pill mock';
    llmPill.textContent = '● Mock（离线）';
  } else if (snap.llm) {
    llmPill.className = 'pill btn-pill live';
    llmPill.textContent = `● ${snap.llm.label} · ${snap.llm.model}`;
  }

  // Downloads & compare
  const dlStep = el('downloadStep');
  const dlStl = el('downloadStl');
  if (snap.artifacts?.step) {
    dlStep.href = snap.artifacts.step;
    dlStep.classList.remove('disabled');
  } else {
    dlStep.removeAttribute('href');
    dlStep.classList.add('disabled');
  }
  if (snap.artifacts?.stl) {
    dlStl.href = snap.artifacts.stl;
    dlStl.classList.remove('disabled');
  } else {
    dlStl.removeAttribute('href');
    dlStl.classList.add('disabled');
  }
  el('compareBtn').disabled = !snap.prev_model_url;

  // Recovery bar
  el('recoveryBar').classList.toggle('visible', snap.status === 'failed');

  // Trace
  const traceList = el('traceList');
  if (snap.trace && snap.trace.length) {
    traceList.innerHTML = snap.trace
      .map(
        (t) => `
      <div class="trace-item ${t.ok ? '' : 'fail'}">
        <div class="trace-head">
          <span>#${t.step ?? ''} ${t.action || ''}</span>
          <span>${t.latency_ms ? t.latency_ms + ' ms' : ''}</span>
        </div>
        <div class="trace-detail">${escapeHtml(t.detail || '')}</div>
      </div>`
      )
      .join('');
  }

  // Validation
  const valBox = el('validationBox');
  if (snap.validation) {
    const v = snap.validation;
    const rows = (v.checks || [])
      .map(
        (c) => `
      <tr>
        <td><code>${escapeHtml(c.id)}</code></td>
        <td>${c.expected ?? ''}</td>
        <td>${typeof c.actual === 'number' ? c.actual.toFixed(3) : (c.actual ?? '')}</td>
        <td>${c.tol != null ? '±' + c.tol : '—'}</td>
        <td>${c.ok ? '✅' : '❌'}</td>
      </tr>`
      )
      .join('');
    const assumptions = (snap.plan?.assumptions || [])
      .map((a) => `<li>${escapeHtml(a)}</li>`)
      .join('');
    valBox.innerHTML = `
      <div style="font-weight:700; margin-bottom:8px;">
        ${v.passed ? '✅ 校验全部通过' : '❌ 校验未通过'}（${v.runtime_ms} ms）
      </div>
      <table class="val-table">
        <thead><tr><th>检查项</th><th>期望</th><th>实测</th><th>容差</th><th>结果</th></tr></thead>
        <tbody>${rows}</tbody>
      </table>
      ${assumptions ? `<div style="margin-top:10px; font-weight:600;">假设</div><ul style="padding-left:18px; margin:4px 0;">${assumptions}</ul>` : ''}
      ${snap.artifacts?.views_4panel ? `<div style="margin-top:10px; font-weight:600;">四视图 BREP 检查图</div><img src="${snap.artifacts.views_4panel}" alt="4视图" style="width:100%; border-radius:8px; border:1px solid var(--border); margin-top:6px;" />` : ''}
      ${snap.error_log ? `<div style="margin-top:10px; font-weight:600; color:var(--err);">stderr</div><pre class="code-pre" style="margin-top:4px;">${escapeHtml(snap.error_log)}</pre>` : ''}
    `;
  }

  // Code
  el('codePre').textContent = snap.model_py || '# 尚无生成的脚本';

  // Parts Table
  renderPartsTable(snap.parts || []);
  renderParamSliders();

  // HUD + 3D Viewport
  if (snap.model_url) {
    el('emptyOverlay').classList.add('hidden');
    el('mainLabel').style.display = 'block';
    el('mainLabel').textContent = `当前 v${snap.version}`;
    mainView.loadUrl(snap.model_url, fitCamera);
    if (state.compareMode && snap.prev_model_url) {
      el('prevBox').classList.add('visible');
      el('prevLabel').textContent = `上一版 v${snap.prev_version}`;
      prevView.loadUrl(snap.prev_model_url, fitCamera);
    } else {
      el('prevBox').classList.remove('visible');
    }
    const ms = snap.metrics_summary;
    if (ms && ms.bbox) {
      const b = ms.bbox;
      const dx = (b[3] - b[0]).toFixed(1);
      const dy = (b[4] - b[1]).toFixed(1);
      const dz = (b[5] - b[2]).toFixed(1);
      const vol = ms.volume ? Number(ms.volume).toFixed(0) : '-';
      const solids = ms.counts?.solid ?? '-';
      el('hudBox').style.display = 'block';
      el('hudBox').textContent = `包围盒 ${dx} × ${dy} × ${dz} mm ｜ 体积 ${vol} mm³ ｜ 实体数 ${solids}`;
    }
  } else {
    el('emptyOverlay').classList.remove('hidden');
    el('mainLabel').style.display = 'none';
    el('hudBox').style.display = 'none';
  }
}

function renderPartsTable(parts) {
  const box = el('partsList');
  if (!parts.length) {
    box.innerHTML = '<div style="padding:12px; color:var(--muted);">生成模型后显示主要部件；点击行可在 3D 中高亮并筛选参数。</div>';
    el('citePartBtn').style.display = 'none';
    return;
  }
  if (!parts.some((p) => p.id === state.selectedPartId)) {
    state.selectedPartId = '__all__';
  }
  box.innerHTML = '';
  for (const p of parts) {
    const row = document.createElement('div');
    row.className = `part-row${p.id === state.selectedPartId ? ' selected' : ''}`;
    const rgb = p.color && p.color.length === 3
      ? `rgb(${Math.round(p.color[0] * 255)}, ${Math.round(p.color[1] * 255)}, ${Math.round(p.color[2] * 255)})`
      : '#94a3b8';
    row.innerHTML = `
      <div class="part-main">
        <span class="color-dot" style="background:${rgb};"></span>
        <div>
          <div class="part-name">${escapeHtml(p.name)}</div>
          <div class="part-meta">${escapeHtml(p.note || p.op || '')}</div>
        </div>
      </div>
      <span class="badge ${p.kind === '独立部件' ? 'ind' : ''}">${escapeHtml(p.kind)}</span>
    `;
    row.onclick = () => {
      state.selectedPartId = p.id;
      renderPartsTable(parts);
      renderParamSliders();
      mainView.applyHighlight(p.id);
      if (state.compareMode) prevView.applyHighlight(p.id);
      el('citePartBtn').style.display = p.id === '__all__' ? 'none' : 'inline-flex';
    };
    box.appendChild(row);
  }
  el('citePartBtn').style.display = state.selectedPartId === '__all__' ? 'none' : 'inline-flex';
}

function renderParamSliders() {
  const box = el('paramsList');
  const snap = state.snapshot;
  if (!snap || !snap.param_specs || !snap.param_specs.length) {
    box.innerHTML = '<div style="color:var(--muted);">暂无可调参数。</div>';
    return;
  }
  const selected = (snap.parts || []).find((p) => p.id === state.selectedPartId);
  const allowedKeys = selected && selected.params ? new Set(selected.params) : null;
  const specs = allowedKeys
    ? snap.param_specs.filter((s) => allowedKeys.has(s.key))
    : snap.param_specs;

  el('paramHint').textContent = selected
    ? `当前选中「${selected.name}」· ${specs.length} 项参数（拖动松手实时重建）`
    : '拖动滑条松手或改数值回车，自动实时重建模型。';

  box.innerHTML = '';
  for (const spec of specs) {
    const item = document.createElement('div');
    item.className = 'param-item';
    item.innerHTML = `
      <div class="param-top">
        <span class="param-key">${escapeHtml(spec.key)}</span>
        <input class="param-num" type="number" step="${spec.step}" value="${spec.value}" />
      </div>
      <input class="param-range" type="range" min="${spec.min}" max="${spec.max}" step="${spec.step}" value="${spec.value}" />
    `;
    const numInput = item.querySelector('.param-num');
    const rangeInput = item.querySelector('.param-range');

    rangeInput.addEventListener('input', () => {
      numInput.value = rangeInput.value;
    });
    rangeInput.addEventListener('change', () => {
      applySingleParam(spec.key, parseFloat(rangeInput.value));
    });
    numInput.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') applySingleParam(spec.key, parseFloat(numInput.value));
    });
    numInput.addEventListener('change', () => {
      const v = parseFloat(numInput.value);
      if (!Number.isNaN(v)) applySingleParam(spec.key, v);
    });
    box.appendChild(item);
  }
}

async function applySingleParam(key, val) {
  if (Number.isNaN(val) || state.busy || !state.sessionId) return;
  const canZero = /(angle|notch|slot|fillet|chamfer|gap|offset|phase)/i.test(key);
  if (!canZero && val <= 0) {
    appendChat('agent', `零 Token 参数守卫：${key}=${val} 必须大于 0`, true);
    renderParamSliders();
    return;
  }
  setBusy(true);
  try {
    const res = await fetch(`/api/session/${state.sessionId}/params`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ patch: { [key]: val } }),
    });
    const snap = await res.json();
    if (!res.ok) throw new Error(snap.detail || '参数应用失败');
    appendChat('agent', `实时调参 ${key}=${val} → ${snap.message}`, snap.status === 'failed');
    renderSnapshot(snap, { fitCamera: false });
  } catch (err) {
    appendChat('agent', `参数修改失败：${err.message}`, true);
  } finally {
    setBusy(false);
  }
}

async function sendChat(text) {
  const msg = (text || '').trim();
  if (!msg || state.busy) return;
  if (!state.sessionId) await initSession();
  appendChat('user', msg);
  el('chatInput').value = '';
  setBusy(true);
  try {
    const res = await fetch(`/api/session/${state.sessionId}/chat`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ message: msg }),
    });
    const snap = await res.json();
    if (!res.ok) throw new Error(snap.detail || '请求失败');
    let reply = snap.message || '';
    if (snap.questions && snap.questions.length) {
      reply += '\n' + snap.questions.map((q) => `• ${q.text}`).join('\n');
    }
    appendChat('agent', reply, snap.status === 'failed');
    state.selectedPartId = '__all__';
    renderSnapshot(snap, { fitCamera: true });
  } catch (err) {
    appendChat('agent', `请求异常：${err.message}`, true);
  } finally {
    setBusy(false);
  }
}

async function initSession() {
  const res = await fetch('/api/session', { method: 'POST' });
  const snap = await res.json();
  state.selectedPartId = '__all__';
  renderSnapshot(snap);
}

// ---------------------------------------------------------------------------
// Model Settings Modal
// ---------------------------------------------------------------------------
async function loadConfig() {
  const res = await fetch('/api/config');
  state.config = await res.json();
  const sel = el('providerSelect');
  sel.innerHTML = state.config.providers
    .map((p) => `<option value="${p.key}">${escapeHtml(p.label)}</option>`)
    .join('');
  sel.value = state.config.provider;
  syncProviderFields(state.config.provider, true);

  const pill = el('modelBtn');
  if (state.config.using_mock) {
    pill.className = 'pill btn-pill mock';
    pill.textContent = '● Mock（离线）';
  } else {
    pill.className = 'pill btn-pill live';
    pill.textContent = `● ${state.config.label} · ${state.config.model}`;
  }
}

function syncProviderFields(providerKey, keepInitial = false) {
  const p = (state.config?.providers || []).find((x) => x.key === providerKey);
  if (!p) return;
  el('modelOptions').innerHTML = p.models.map((m) => `<option value="${m}">`).join('');
  el('modelInput').value = keepInitial ? state.config.model : p.default_model;
  el('baseUrlInput').value = keepInitial ? state.config.base_url : p.base_url;
  el('apiKeyInput').value = '';
  el('apiKeyInput').placeholder = p.has_env_key
    ? '已从环境变量/密钥文件读取，留空即可'
    : (p.needs_key ? `填写 API Key（或 ${p.api_key_env}）` : '无需密钥');
  el('tempInput').value = state.config.temperature;
  el('tempVal').textContent = String(state.config.temperature);
  el('modelTestMsg').textContent = p.note || '可点击测试连接或应用模型。';
}

function escapeHtml(str) {
  return String(str ?? '')
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;');
}

// ---------------------------------------------------------------------------
// DOM Events
// ---------------------------------------------------------------------------
document.querySelectorAll('.tab-btn').forEach((btn) => {
  btn.onclick = () => {
    document.querySelectorAll('.tab-btn').forEach((b) => b.classList.remove('active'));
    document.querySelectorAll('.tab-body').forEach((b) => b.classList.remove('active'));
    btn.classList.add('active');
    el('tab-' + btn.dataset.tab).classList.add('active');
  };
});

el('sendBtn').onclick = () => sendChat(el('chatInput').value);
el('chatInput').addEventListener('keydown', (e) => {
  if (e.key === 'Enter' && !e.shiftKey) {
    e.preventDefault();
    sendChat(el('chatInput').value);
  }
});

document.querySelectorAll('[data-recovery]').forEach((btn) => {
  btn.onclick = () => sendChat(btn.dataset.recovery);
});

el('newSessionBtn').onclick = async () => {
  el('chatMessages').innerHTML =
    '<div class="msg agent">已开启新会话。请描述你想创建的零件或装配体需求。</div>';
  await initSession();
};

el('compareBtn').onclick = () => {
  state.compareMode = !state.compareMode;
  el('compareBtn').classList.toggle('active', state.compareMode);
  if (state.snapshot) renderSnapshot(state.snapshot, { fitCamera: true });
  setTimeout(() => {
    mainView.resize();
    prevView.resize();
  }, 60);
};

document.querySelectorAll('[data-view]').forEach((btn) => {
  btn.onclick = () => {
    mainView.setView(btn.dataset.view);
    if (state.compareMode) prevView.setView(btn.dataset.view);
  };
});

el('wireBtn').onclick = () => {
  state.wireframe = !state.wireframe;
  el('wireBtn').classList.toggle('active', state.wireframe);
  mainView.applyWireframe(state.wireframe);
  prevView.applyWireframe(state.wireframe);
};

el('explodeRange').addEventListener('input', (e) => {
  const val = Number(e.target.value);
  mainView.applyExplode(val);
  prevView.applyExplode(val);
});

const updateClip = () => {
  const on = el('clipEnable').checked;
  el('clipRange').disabled = !on;
  mainView.setClip(on, el('clipAxis').value, Number(el('clipRange').value));
};
el('clipEnable').onchange = updateClip;
el('clipAxis').onchange = updateClip;
el('clipRange').oninput = updateClip;

// 3D Measurement (click 2 surface points -> distance + insert into chat)
el('measureBtn').onclick = () => {
  state.measureMode = !state.measureMode;
  el('measureBtn').classList.toggle('active', state.measureMode);
  el('measureBanner').classList.toggle('visible', state.measureMode);
  if (!state.measureMode) {
    state.measurePoints = [];
    mainView.clearMeasure();
  }
};

el('mainBox').addEventListener('click', (e) => {
  if (!state.measureMode) return;
  const pt = mainView.pickPoint(e.clientX, e.clientY);
  if (!pt) return;
  if (state.measurePoints.length >= 2) state.measurePoints = [];
  state.measurePoints.push(pt);
  mainView.drawMeasure(state.measurePoints);
  if (state.measurePoints.length === 1) {
    el('measureText').textContent = `起点 (${pt.x.toFixed(1)}, ${pt.y.toFixed(1)}, ${pt.z.toFixed(1)})，请点击第二点`;
    el('sendMeasureBtn').style.display = 'none';
  } else {
    const [p1, p2] = state.measurePoints;
    const dist = p1.distanceTo(p2);
    el('measureText').textContent = `实测距离：${dist.toFixed(2)} mm`;
    el('sendMeasureBtn').style.display = 'inline-flex';
  }
});

el('clearMeasureBtn').onclick = () => {
  state.measurePoints = [];
  mainView.clearMeasure();
  el('measureText').textContent = '点击模型表面两个点进行测距';
  el('sendMeasureBtn').style.display = 'none';
};

el('sendMeasureBtn').onclick = () => {
  if (state.measurePoints.length < 2) return;
  const [p1, p2] = state.measurePoints;
  const d = p1.distanceTo(p2).toFixed(2);
  const note = `[三维测量 ${d} mm: (${p1.x.toFixed(1)},${p1.y.toFixed(1)},${p1.z.toFixed(1)}) → (${p2.x.toFixed(1)},${p2.y.toFixed(1)},${p2.z.toFixed(1)})] `;
  el('chatInput').value = note + el('chatInput').value;
  el('chatInput').focus();
};

el('citePartBtn').onclick = () => {
  if (!state.selectedPartId || state.selectedPartId === '__all__') return;
  const part = (state.snapshot?.parts || []).find((p) => p.id === state.selectedPartId);
  const label = part ? `${part.name} (${part.id})` : state.selectedPartId;
  el('chatInput').value = `[选中部件: ${label}] ` + el('chatInput').value;
  el('chatInput').focus();
};

// Modal handlers
el('modelBtn').onclick = () => el('modelModal').classList.add('open');
el('closeModalBtn').onclick = () => el('modelModal').classList.remove('open');
el('cancelModelBtn').onclick = () => el('modelModal').classList.remove('open');
el('providerSelect').onchange = (e) => syncProviderFields(e.target.value, false);
el('tempInput').oninput = (e) => { el('tempVal').textContent = e.target.value; };

const gatherModelReq = () => ({
  provider: el('providerSelect').value,
  model: el('modelInput').value,
  api_key: el('apiKeyInput').value || null,
  base_url: el('baseUrlInput').value,
  temperature: parseFloat(el('tempInput').value),
  session_id: state.sessionId,
});

el('testModelBtn').onclick = async () => {
  el('modelTestMsg').textContent = '正在测试连接…';
  const res = await fetch('/api/model/test', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(gatherModelReq()),
  });
  const data = await res.json();
  el('modelTestMsg').textContent = (data.ok ? '✅ ' : '❌ ') + data.message;
};

el('applyModelBtn').onclick = async () => {
  const res = await fetch('/api/model/apply', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(gatherModelReq()),
  });
  state.config = await res.json();
  const pill = el('modelBtn');
  if (state.config.using_mock) {
    pill.className = 'pill btn-pill mock';
    pill.textContent = '● Mock（离线）';
  } else {
    pill.className = 'pill btn-pill live';
    pill.textContent = `● ${state.config.label} · ${state.config.model}`;
  }
  el('modelModal').classList.remove('open');
};

await loadConfig();
await initSession();
