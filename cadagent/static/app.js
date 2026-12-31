import { computeAdaptiveGridSpec, setupTheme, viewportPalette } from './theme.js';
import { setupExports } from './studio-export.js';
import { parameterChanges, setupVersionComparison } from './version-comparison.js';
import { prepareExplosion, positionExplosion } from './exploded-view.js';
import { titleForModel, addGroupIcon, setFill, bindOrientation, appendVersionCard } from './workspace.js';
import * as THREE from 'three';
import { OrbitControls } from '/static/vendor/three/OrbitControls.js';
import { GLTFLoader } from '/static/vendor/three/GLTFLoader.js';
import { STLLoader } from '/static/vendor/three/STLLoader.js';
import { setupPaneLayout } from './pane-layout.js';
import { bindSurfaceTap, meshPartId, pickSurface, revealPickedPart, setupClipTools } from './inspection-tools.js';
import { setupChatHistory } from '/static/chat-history.js';
import {
  trackRunSteps, describeSteps, showSource, moduleColors, moduleError, addFeedback, setupQuickFeedback,
} from './live-feedback.js';
import { describeModel, collectPartGroups, parametersForGroups, spokeParameter } from './model-inspector.js';
import { invalidParameter, setupParamPanel, validParameterValue } from './param-panel.js';
import { catmullRomScalar } from './motion-math.js';

const state = {
  sessionId: null,
  snapshot: null,
  selectedPartId: '__all__',
  selectedPartGroups: new Set(),
  expandedPartGroups: new Set(),
  partGroups: new Map(),
  parameterDrafts: new Map(),
  versionDrafts: new Map(),
  wireframe: false,
  measureMode: false,
  measurePoints: [],
  busy: false,
  canSteer: false,
  codeActiveFile: '__model_py__',
  codeAutoFollow: true,
  pendingImages: [],
  config: null,
};

const el = (id) => document.getElementById(id);
const saveChatMessage = setupChatHistory({ resume: resumeHistorySession });

function selectedPartIds() {
  if (!state.selectedPartGroups.size) {
    return new Set(state.selectedPartId === '__all__' ? [] : [state.selectedPartId]);
  }
  return new Set([...state.selectedPartGroups].flatMap(
    (key) => state.partGroups.get(key).parts.map((part) => part.id),
  ));
}

// ---------------------------------------------------------------------------
// Three.js Viewport Controller
// ---------------------------------------------------------------------------
function disposeObject(root) {
  const geometries = new Set();
  const materials = new Set();
  root.traverse((node) => {
    if (node.geometry) geometries.add(node.geometry);
    for (const material of [node.material].flat()) {
      if (material) materials.add(material);
    }
  });
  for (const geometry of geometries) geometry.dispose();
  for (const material of materials) material.dispose();
}

class CadViewport {
  constructor(container) {
    this.container = container;
    this.palette = viewportPalette();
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
    this.keepFramed = true;
    this.controls.addEventListener('start', () => { this.keepFramed = false; });
    this.controls.addEventListener('change', () => {
      if (!this.container.hidden && this.container.clientWidth) markPreset(this.camera);
      this.updateAdaptiveGrid();
    });

    // 3-point CAD studio lighting
    this.scene.add(new THREE.HemisphereLight(0xffffff, 0xb3c5d0, 1.48));
    const key = new THREE.DirectionalLight(0xfffcf7, 1.94);
    key.position.set(180, -140, 260);
    this.scene.add(key);
    const fill = new THREE.DirectionalLight(0xdbeafe, 0.65);
    fill.position.set(-180, 180, 100);
    this.scene.add(fill);
    const rim = new THREE.DirectionalLight(0xffffff, 0.45);
    rim.position.set(0, 220, -140);
    this.scene.add(rim);

    // XY ground grid (Z-up, dynamically scaled to model bounds & camera distance)
    this.grid = new THREE.Group();
    const initialSpec = computeAdaptiveGridSpec(null, 0);
    this._gridSpec = initialSpec;
    const grid = new THREE.GridHelper(initialSpec.size, initialSpec.divisions, this.palette.major, this.palette.minor);
    grid.material.transparent = true;
    grid.material.opacity = this.palette.gridOpacity;
    grid.rotation.x = Math.PI / 2;
    this.gridAxes = new THREE.AxesHelper(initialSpec.axesSize);
    this.gridAxes.visible = false;
    this.grid.add(grid, this.gridAxes);
    this.scene.add(this.grid);
    this.grid.visible = el('showGrid').checked;

    this.modelRoot = new THREE.Group();
    this.scene.add(this.modelRoot);
    this.overlayRoot = new THREE.Group();
    this.scene.add(this.overlayRoot);
    this.overlayBox = new THREE.Box3();
    this.overlayParts = [];
    this.overlayOpacity = 0.3;
    this.overlayLoadTicket = 0;
    this.overlayUrl = null;

    this.measureGroup = new THREE.Group();
    this.scene.add(this.measureGroup);

    this.clipPlane = new THREE.Plane(new THREE.Vector3(0, 0, -1), 1000);
    this.clip = { enabled: false, axis: 'z', ratio: 0, flipped: false };
    this.clipGuide = new THREE.Group();
    const surface = new THREE.Mesh(
      new THREE.PlaneGeometry(1, 1),
      new THREE.MeshBasicMaterial({
        color: this.palette.clip, transparent: true, opacity: this.palette.clipOpacity, depthWrite: false, side: THREE.DoubleSide,
      })
    );
    surface.add(new THREE.LineSegments(
      new THREE.EdgesGeometry(surface.geometry),
      new THREE.LineBasicMaterial({ color: this.palette.rim, transparent: true, opacity: 0.8, depthWrite: false })
    ));
    this.clipSurface = surface;
    this.clipArrow = new THREE.ArrowHelper(new THREE.Vector3(0, 0, 1), new THREE.Vector3(), 1, new THREE.Color(this.palette.rim));
    this.clipGuide.add(surface, this.clipArrow);
    this.clipGuide.visible = false;
    this.scene.add(this.clipGuide);

    this.partMeshes = [];
    this.modelBox = new THREE.Box3();
    this.explodeFactor = 0;
    this.explodeMode = 'vertical';
    this.motion = {
      seq: null,
      playing: false,
      progress: 0,
      q: 0,
      speed: 1,
      dir: 1,
      lastTs: 0,
      baseOrigins: null,
      analytic: null,
      tracks: null,
      rigidKeyframes: null,
      meshFrames: [],
      activeMeshIdx: -1,
      onTick: null,
    };
    this.loadedUrl = null;
    this.loadTicket = 0;

    this.gltfLoader = new GLTFLoader();
    this.stlLoader = new STLLoader();
    this.raycaster = new THREE.Raycaster();

    bindOrientation(this);
    this._resizeObserver = new ResizeObserver(() => this.resize());
    this._resizeObserver.observe(container);
    this.resize();
    this._animate();
  }

  updateAdaptiveGrid({ force = false } = {}) {
    if (!this.grid) return;
    const box = this.modelBox && !this.modelBox.isEmpty() ? this.displayBounds() : null;
    const camDist = this.camera && this.controls ? this.camera.position.distanceTo(this.controls.target) : 0;
    const spec = computeAdaptiveGridSpec(box, camDist);
    const prev = this._gridSpec;
    const sizeChanged = !prev || prev.size !== spec.size || prev.divisions !== spec.divisions;
    const axesChanged = !prev || Math.abs(prev.axesSize - spec.axesSize) > 1;
    if (force || sizeChanged) {
      const oldGrid = this.grid.children[0];
      const replacement = new THREE.GridHelper(spec.size, spec.divisions, this.palette.major, this.palette.minor);
      oldGrid.geometry.dispose();
      oldGrid.geometry = replacement.geometry;
      oldGrid.material.opacity = this.palette.gridOpacity;
      replacement.material.dispose();
    }
    if (force || axesChanged) {
      const oldAxes = this.gridAxes;
      const newAxes = new THREE.AxesHelper(spec.axesSize);
      newAxes.visible = oldAxes.visible;
      this.grid.remove(oldAxes);
      oldAxes.geometry?.dispose?.();
      oldAxes.material?.dispose?.();
      this.gridAxes = newAxes;
      this.grid.add(newAxes);
    }
    this.grid.position.set(spec.centerX, spec.centerY, spec.floorZ);
    this._gridSpec = spec;
  }

  applyPalette(palette, gridVisible) {
    this.grid.visible = gridVisible;
    const colorsChanged = this.palette.major !== palette.major || this.palette.minor !== palette.minor;
    const opacityChanged = this.palette.gridOpacity !== palette.gridOpacity;
    this.palette = palette;
    if (colorsChanged || opacityChanged) {
      this.updateAdaptiveGrid({ force: true });
    }
    for (const {edges} of this.partMeshes) {
      edges.material.color.set(palette.edge);
      edges.material.opacity = palette.edgeOpacity;
    }
    this.overlayParts[0]?.mesh.material.color.set(palette.overlay);
    for (const mark of this.measureGroup.children) mark.material.color.set(palette.measure);
    this.clipSurface.material.color.set(palette.clip);
    this.clipSurface.material.opacity = palette.clipOpacity;
    this.clipSurface.children[0].material.color.set(palette.rim);
    this.clipArrow.setColor(new THREE.Color(palette.rim));
    if (this === mainView && this.loadedUrl === state.snapshot?.model_url) this.applyHighlight(selectedPartIds());
  }

  resize() {
    const w = this.container.clientWidth;
    const h = this.container.clientHeight;
    if (!w || !h) return;
    const aspect = w / h;
    if (!this.keepFramed && !this.modelBox.isEmpty()) {
      const offset = this.camera.position.clone().sub(this.controls.target);
      const scale = this.fitAngleSine(this.camera.aspect) / this.fitAngleSine(aspect);
      const distance = Math.min(offset.length() * scale, this.controls.maxDistance);
      this.camera.position.copy(this.controls.target).add(offset.setLength(distance));
    }
    this.camera.aspect = aspect;
    this.camera.updateProjectionMatrix();
    this.renderer.setSize(w, h);
    if (this.keepFramed && !this.modelBox.isEmpty()) this.setView("fit");
  }

  _animate() {
    requestAnimationFrame(() => this._animate());
    if (!this.container.clientWidth) return;
    if (this.motion.playing && this.motion.seq) {
      const now = performance.now();
      const dt = this.motion.lastTs ? Math.min(0.1, (now - this.motion.lastTs) / 1000) : 0;
      this.motion.lastTs = now;
      const seq = this.motion.seq;
      if (seq.mode === 'rigid' && seq.analytic_all && seq.loop) {
        const span = (seq.end - seq.start) || 360;
        this.motion.q += dt * (this.motion.speed || 1) * span * 0.25;
        const p = (((this.motion.q - seq.start) / span) % 1 + 1) % 1;
        this.motion.progress = p;
        this.applyMotionAtValue(this.motion.q, p);
        if (this.motion.onTick) this.motion.onTick(p, this.motion.q);
      } else {
        const step = dt * (this.motion.speed || 1) * 0.25;
        if (seq.loop) {
          this.motion.progress = (this.motion.progress + step) % 1.0;
        } else {
          let p = this.motion.progress + step * this.motion.dir;
          if (p >= 1.0) { p = 1.0; this.motion.dir = -1; }
          else if (p <= 0.0) { p = 0.0; this.motion.dir = 1; }
          this.motion.progress = p;
        }
        this.motion.q = seq.start + (seq.end - seq.start) * this.motion.progress;
        this.applyMotionProgress(this.motion.progress);
        if (this.motion.onTick) this.motion.onTick(this.motion.progress, this.currentMotionValue());
      }
    }
    this.controls.update();
    this.renderer.render(this.scene, this.camera);
  }

  clearModel() {
    this.clearMotion();
    disposeObject(this.modelRoot);
    this.modelRoot.clear();
    this.partMeshes = [];
    this.modelBox.makeEmpty();
    this.gridAxes.visible = false;
    this.updateAdaptiveGrid();
    this.clipGuide.visible = false;
    this.clearMeasure();
  }

  async fetchModel(url) {
    const cacheUrl = url + (url.includes('?') ? '&' : '?') + 't=' + Date.now();
    if (new URL(url, location.href).pathname.toLowerCase().endsWith('.glb')) {
      const gltf = await new Promise((resolve, reject) =>
        this.gltfLoader.load(cacheUrl, resolve, undefined, reject)
      );
      return gltf.scene;
    }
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
    const model = new THREE.Mesh(geom, mat);
    model.name = '__all__';
    return model;
  }

  async loadUrl(url, fitCamera = true) {
    const ticket = ++this.loadTicket;
    if (!url) {
      this.clearModel();
      this.loadedUrl = null;
      return;
    }
    if (url === this.loadedUrl) {
      if (fitCamera) this.setView('fit');
      return;
    }
    const model = await this.fetchModel(url);
    if (ticket !== this.loadTicket) {
      disposeObject(model);
      return;
    }
    const firstModel = !this.loadedUrl;
    this.clearModel();
    this.modelRoot.add(model);
    this.gridAxes.visible = true;
    model.traverse((obj) => {
      if (obj.isMesh) this._prepareMesh(obj, meshPartId(obj));
    });
    this.loadedUrl = url;
    this.modelBox.setFromObject(this.modelRoot);
    prepareExplosion(this.partMeshes, this.modelBox);

    if (this === mainView) this.applyHighlight(selectedPartIds());
    this.applyWireframe(state.wireframe);
    this.applyExplode(this.explodeFactor);
    this.updateAdaptiveGrid();
    this.setClip(this.clip);
    if (fitCamera || firstModel) this.setView('iso');
    else if (this.keepFramed) this.setView('fit');
  }

  async loadOverlay(url) {
    const ticket = ++this.overlayLoadTicket;
    if (url && url === this.overlayUrl) return;
    disposeObject(this.overlayRoot);
    this.overlayRoot.clear();
    this.overlayBox.makeEmpty();
    this.overlayParts = [];
    this.overlayUrl = null;
    this.setClip(this.clip);
    if (!url) {
      if (this.explodeFactor) this.grid.position.z = Math.min(0, this.displayBounds().min.z);
      return;
    }
    const model = await this.fetchModel(url);
    if (ticket !== this.overlayLoadTicket) {
      disposeObject(model);
      return;
    }
    const material = new THREE.MeshBasicMaterial({
      color: this.palette.overlay, transparent: true, opacity: this.overlayOpacity, depthWrite: false, depthTest: false,
    });
    const sourceMaterials = new Set();
    model.traverse((mesh) => {
      if (!mesh.isMesh) return;
      for (const source of [mesh.material].flat()) sourceMaterials.add(source);
      mesh.material = material;
      mesh.renderOrder = 2;
      this.overlayParts.push({ mesh });
    });
    for (const source of sourceMaterials) source.dispose();
    this.overlayRoot.add(model);
    this.overlayBox.setFromObject(this.overlayRoot);
    prepareExplosion(this.overlayParts, this.overlayBox);
    this.overlayUrl = url;
    this.applyExplode(this.explodeFactor);
    this.setClip(this.clip);
    this.setView('fit');
  }

  setOverlayOpacity(opacity) {
    this.overlayOpacity = opacity;
    const material = this.overlayParts[0]?.mesh.material;
    if (material) material.opacity = opacity;
  }

  _prepareMesh(mesh, partId) {
    const mat = mesh.material.clone();
    mat.side = THREE.DoubleSide;
    mat.transparent = false;
    mat.opacity = 1.0;
    if (this.clip.enabled) mat.clippingPlanes = [this.clipPlane];
    mesh.material = mat;

    const baseColor = mat.color ? mat.color.clone() : new THREE.Color(0xb0bed0);
    const edges = new THREE.LineSegments(
      new THREE.EdgesGeometry(mesh.geometry, 38),
      new THREE.LineBasicMaterial({ color: this.palette.edge, transparent: true, opacity: this.palette.edgeOpacity })
    );
    edges.visible = state.wireframe;
    mesh.add(edges);

    this.partMeshes.push({
      partId,
      mesh,
      edges,
      baseColor,
    });
  }

  applyHighlight(selectedIds) {
    const hasSelection = this.partMeshes.some((item) => selectedIds.has(item.partId));
    for (const item of this.partMeshes) {
      const mat = item.mesh.material;
      if (!hasSelection || this.partMeshes.length <= 1) {
        mat.color.copy(item.baseColor);
        mat.emissive.setHex(0x000000);
        mat.transparent = false;
        mat.opacity = 1.0;
      } else if (selectedIds.has(item.partId)) {
        mat.color.set(this.palette.selection);
        mat.emissive.set(this.palette.glow);
        mat.transparent = false;
        mat.opacity = 1.0;
      } else {
        mat.color.set(this.palette.ghost);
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
    positionExplosion(this.partMeshes, this.explodeMode, percent);
    positionExplosion(this.overlayParts, this.explodeMode, percent);
    // Keep the ground plane beneath the lowest visible layer.
    this.grid.position.z = percent ? Math.min(0, this.displayBounds().min.z) : 0;
  }

  currentMotionValue() {
    const seq = this.motion.seq;
    if (!seq || !seq.values?.length) return null;
    if (seq.mode === 'rigid' && seq.analytic_all && seq.loop) {
      return this.motion.q;
    }
    if (seq.loop) {
      const span = seq.end - seq.start;
      return seq.start + span * this.motion.progress;
    }
    const vals = seq.values;
    const f = this.motion.progress * (vals.length - 1);
    const i = Math.min(vals.length - 1, Math.floor(f));
    const j = Math.min(vals.length - 1, i + 1);
    return THREE.MathUtils.lerp(vals[i], vals[j], f - i);
  }

  _resolvePartMotionEntry(map, pid) {
    if (!map) return undefined;
    if (map[pid]) return map[pid];
    for (const [k, val] of Object.entries(map)) {
      if (pid.startsWith(k + '_')) return val;
    }
    return undefined;
  }

  async setMotionSequence(seq, onTick = null) {
    this.clearMotion();
    if (!seq) return;
    this.motion.seq = seq;
    this.motion.onTick = onTick;
    this.motion.progress = 0;
    this.motion.q = Number(seq.start) || 0;
    this.motion.dir = 1;
    if (seq.mode === 'rigid') {
      const baseOrigins = {};
      for (const [cid, arr] of Object.entries(seq.base_origins || {})) {
        if (Array.isArray(arr) && arr.length === 3) {
          baseOrigins[cid] = new THREE.Vector3(arr[0], arr[1], arr[2]);
        }
      }
      this.motion.baseOrigins = baseOrigins;

      const tracks = {};
      for (const [tid, tdesc] of Object.entries(seq.tracks || {})) {
        if (!tdesc || !Array.isArray(tdesc.origins) || !Array.isArray(tdesc.quats)) continue;
        const origins = tdesc.origins.map((pt) => new THREE.Vector3(pt[0], pt[1], pt[2]));
        const quats = tdesc.quats.map((qt) => new THREE.Quaternion(qt[0], qt[1], qt[2], qt[3]).normalize());
        const invQuats = quats.map((q) => q.clone().conjugate());
        tracks[tid] = { origins, quats, invQuats };
      }
      this.motion.tracks = tracks;

      const analytic = {};
      for (const [cid, desc] of Object.entries(seq.analytic || {})) {
        if (!desc) continue;
        if (desc.type === 'spin') {
          analytic[cid] = {
            type: 'spin',
            pivot: new THREE.Vector3(...desc.pivot),
            axis: new THREE.Vector3(...desc.axis).normalize(),
            rate: Number(desc.rate) || 0,
            q0: Number(desc.q0) || 0,
          };
        } else if (desc.type === 'orbit') {
          analytic[cid] = {
            type: 'orbit',
            center: new THREE.Vector3(...desc.center),
            axis: new THREE.Vector3(...desc.axis).normalize(),
            r0: new THREE.Vector3(...desc.r0),
            orbit_rate: Number(desc.orbit_rate) || 0,
            base_origin: new THREE.Vector3(...desc.base_origin),
            self_axis: new THREE.Vector3(...desc.self_axis).normalize(),
            self_rate: Number(desc.self_rate) || 0,
            q0: Number(desc.q0) || 0,
          };
        } else if (desc.type === 'track') {
          analytic[cid] = {
            type: 'track',
            track_id: String(desc.track_id || ''),
            index: Number(desc.index) || 0,
            rate: Number(desc.rate) || 0,
            q0: Number(desc.q0) || 0,
          };
        }
      }
      this.motion.analytic = analytic;

      const keyframes = [];
      const tmpScale = new THREE.Vector3();
      for (const fr of seq.frames || []) {
        const parsed = {};
        const origMap = fr.origins || {};
        const rotMap = fr.rotations || {};
        for (const [cid, arr] of Object.entries(fr.transforms || {})) {
          const m = new THREE.Matrix4().fromArray(arr);
          const pos = new THREE.Vector3();
          const quat = new THREE.Quaternion();
          if (Array.isArray(rotMap[cid]) && rotMap[cid].length === 16) {
            quat.setFromRotationMatrix(new THREE.Matrix4().fromArray(rotMap[cid]));
            const o = origMap[cid];
            const origin = Array.isArray(o) && o.length === 3 ? new THREE.Vector3(o[0], o[1], o[2]) : null;
            parsed[cid] = { pos, quat, origin };
          } else {
            m.decompose(pos, quat, tmpScale);
            const o = origMap[cid];
            const origin = Array.isArray(o) && o.length === 3 ? new THREE.Vector3(o[0], o[1], o[2]) : null;
            parsed[cid] = { pos, quat, origin };
          }
        }
        keyframes.push(parsed);
      }
      this.motion.rigidKeyframes = keyframes;
    } else if (seq.mode === 'mesh') {
      const groups = [];
      for (const url of seq.frame_urls || []) {
        const obj = await this.fetchModel(url);
        obj.traverse((m) => {
          if (m.isMesh) {
            m.material = m.material.clone();
            m.material.side = THREE.DoubleSide;
            if (this.clip.enabled) m.material.clippingPlanes = [this.clipPlane];
          }
        });
        obj.visible = false;
        this.scene.add(obj);
        groups.push(obj);
      }
      this.motion.meshFrames = groups;
    }
  }

  applyMotionAtValue(q, uiProgress) {
    const seq = this.motion.seq;
    if (!seq) return;
    if (uiProgress != null) this.motion.progress = Math.max(0, Math.min(1, uiProgress));
    this.motion.q = Number(q);
    if (seq.mode !== 'rigid') {
      this.applyMotionProgress(this.motion.progress);
      return;
    }
    const kfs = this.motion.rigidKeyframes;
    const n = kfs ? kfs.length : 0;
    let i = 0, j = 0, alpha = 0;
    if (n > 0) {
      const scaled = seq.loop ? this.motion.progress * n : this.motion.progress * (n - 1);
      i = Math.floor(scaled) % n;
      j = seq.loop ? (i + 1) % n : Math.min(n - 1, i + 1);
      alpha = scaled - Math.floor(scaled);
    }
    const kfPrev = n > 0 ? kfs[seq.loop ? (i - 1 + n) % n : Math.max(0, i - 1)] : null;
    const kfA = n > 0 ? kfs[i] : null;
    const kfB = n > 0 ? kfs[j] : null;
    const kfNext = n > 0 ? kfs[seq.loop ? (j + 1) % n : Math.min(n - 1, j + 1)] : null;
    const pos = new THREE.Vector3();
    const quat = new THREE.Quaternion();
    const tmpQuat = new THREE.Quaternion();
    const curOrigin = new THREE.Vector3();
    const rotatedBase = new THREE.Vector3();
    const useAnalytic = Boolean(seq.analytic_all) || n === 0;

    for (const item of this.partMeshes) {
      const pid = item.partId || '';
      const desc = useAnalytic ? this._resolvePartMotionEntry(this.motion.analytic, pid) : null;
      if (desc) {
        const dq = this.motion.q - desc.q0;
        if (desc.type === 'spin') {
          quat.setFromAxisAngle(desc.axis, desc.rate * dq);
          rotatedBase.copy(desc.pivot).applyQuaternion(quat);
          pos.copy(desc.pivot).sub(rotatedBase);
        } else if (desc.type === 'track') {
          const tr = this.motion.tracks?.[desc.track_id];
          if (!tr || !tr.origins.length) continue;
          const nt = tr.origins.length;
          const u = (((desc.index + desc.rate * dq) % nt) + nt) % nt;
          const i0 = Math.floor(u) % nt;
          const frac = u - Math.floor(u);
          const ip = (i0 - 1 + nt) % nt;
          const i1 = (i0 + 1) % nt;
          const i2 = (i0 + 2) % nt;
          const oPrev = tr.origins[ip], o0 = tr.origins[i0], o1 = tr.origins[i1], o2 = tr.origins[i2];
          curOrigin.set(
            catmullRomScalar(oPrev.x, o0.x, o1.x, o2.x, frac),
            catmullRomScalar(oPrev.y, o0.y, o1.y, o2.y, frac),
            catmullRomScalar(oPrev.z, o0.z, o1.z, o2.z, frac),
          );
          tmpQuat.slerpQuaternions(tr.quats[i0], tr.quats[i1], frac);
          quat.copy(tmpQuat).multiply(tr.invQuats[desc.index]);
          rotatedBase.copy(tr.origins[desc.index]).applyQuaternion(quat);
          pos.copy(curOrigin).sub(rotatedBase);
        } else {
          if (Math.abs(desc.self_rate) > 1e-9) {
            quat.setFromAxisAngle(desc.self_axis, desc.self_rate * dq);
          } else {
            quat.identity();
          }
          curOrigin.copy(desc.r0).applyAxisAngle(desc.axis, desc.orbit_rate * dq).add(desc.center);
          rotatedBase.copy(desc.base_origin).applyQuaternion(quat);
          pos.copy(curOrigin).sub(rotatedBase);
        }
      } else if (kfA && kfB) {
        const a = this._resolvePartMotionEntry(kfA, pid);
        const b = this._resolvePartMotionEntry(kfB, pid);
        if (!a || !b) continue;
        quat.slerpQuaternions(a.quat, b.quat, alpha);
        const baseOrigin = this._resolvePartMotionEntry(this.motion.baseOrigins, pid);
        if (baseOrigin && a.origin && b.origin) {
          const pEntry = kfPrev ? this._resolvePartMotionEntry(kfPrev, pid) : null;
          const nEntry = kfNext ? this._resolvePartMotionEntry(kfNext, pid) : null;
          if (pEntry?.origin && nEntry?.origin) {
            curOrigin.set(
              catmullRomScalar(pEntry.origin.x, a.origin.x, b.origin.x, nEntry.origin.x, alpha),
              catmullRomScalar(pEntry.origin.y, a.origin.y, b.origin.y, nEntry.origin.y, alpha),
              catmullRomScalar(pEntry.origin.z, a.origin.z, b.origin.z, nEntry.origin.z, alpha),
            );
          } else {
            curOrigin.lerpVectors(a.origin, b.origin, alpha);
          }
          rotatedBase.copy(baseOrigin).applyQuaternion(quat);
          pos.copy(curOrigin).sub(rotatedBase);
        } else {
          pos.lerpVectors(a.pos, b.pos, alpha);
        }
      } else {
        continue;
      }
      item.mesh.matrixAutoUpdate = true;
      item.mesh.position.copy(pos);
      item.mesh.quaternion.copy(quat);
      item.mesh.updateMatrix();
    }
  }

  applyMotionProgress(progress) {
    const seq = this.motion.seq;
    if (!seq) return;
    this.motion.progress = Math.max(0, Math.min(1, progress));
    if (seq.mode === 'rigid') {
      const span = (Number(seq.end) - Number(seq.start)) || 0;
      const q = (seq.analytic_all && seq.loop && Math.abs(this.motion.q - seq.start) > Math.abs(span))
        ? this.motion.q
        : (Number(seq.start) + span * this.motion.progress);
      this.applyMotionAtValue(q, this.motion.progress);
    } else if (seq.mode === 'mesh' && this.motion.meshFrames.length) {
      const n = this.motion.meshFrames.length;
      const idx = seq.loop
        ? Math.floor(this.motion.progress * n) % n
        : Math.min(n - 1, Math.round(this.motion.progress * (n - 1)));
      this.modelRoot.visible = false;
      if (this.motion.activeMeshIdx >= 0 && this.motion.meshFrames[this.motion.activeMeshIdx]) {
        this.motion.meshFrames[this.motion.activeMeshIdx].visible = false;
      }
      if (this.motion.meshFrames[idx]) {
        this.motion.meshFrames[idx].visible = true;
        this.motion.activeMeshIdx = idx;
      }
    }
  }

  clearMotion() {
    this.motion.playing = false;
    this.motion.progress = 0;
    this.motion.q = 0;
    this.motion.dir = 1;
    this.motion.lastTs = 0;
    this.motion.baseOrigins = null;
    this.motion.analytic = null;
    this.motion.tracks = null;
    this.motion.rigidKeyframes = null;
    this.motion.activeMeshIdx = -1;
    this.motion.seq = null;
    for (const item of this.partMeshes) {
      item.mesh.position.set(0, 0, 0);
      item.mesh.quaternion.identity();
      item.mesh.updateMatrix();
    }
    for (const grp of this.motion.meshFrames) {
      this.scene.remove(grp);
      disposeObject(grp);
    }
    this.motion.meshFrames = [];
    this.modelRoot.visible = true;
  }

  displayBounds() {
    if (!this.explodeFactor) return this.modelBox.clone().union(this.overlayBox);
    const bounds = new THREE.Box3().setFromObject(this.modelRoot);
    if (this.overlayParts.length) bounds.expandByObject(this.overlayRoot);
    return bounds;
  }

  setClip({ enabled, axis, ratio, flipped }) {
    const toggled = this.clip.enabled !== enabled;
    this.clip = { enabled, axis, ratio, flipped };
    const normal = new THREE.Vector3();
    const sign = flipped ? 1 : -1;
    normal[axis] = sign;
    const bounds = this.displayBounds();
    const pos = bounds.isEmpty() ? 0 : THREE.MathUtils.lerp(bounds.min[axis], bounds.max[axis], (ratio + 100) / 200);
    this.clipPlane.set(normal, -sign * pos);
    const materials = this.partMeshes.flatMap(({ mesh, edges }) => [mesh.material, edges.material]);
    if (this.overlayParts.length) materials.push(this.overlayParts[0].mesh.material);
    if (toggled) {
      for (const frame of this.motion.meshFrames) {
        frame.traverse(node => { if (node.isMesh) materials.push(node.material); });
      }
    }
    for (const material of materials) {
      // Moving a shared plane does not require recompiling each material.
      if (Boolean(material.clippingPlanes?.length) === enabled) continue;
      material.clippingPlanes = enabled ? [this.clipPlane] : [];
      material.needsUpdate = true;
    }
    this.clipGuide.visible = enabled && !bounds.isEmpty();
    if (!this.clipGuide.visible) return;

    bounds.getCenter(this.clipGuide.position);
    this.clipGuide.position[axis] = pos;
    const size = bounds.getSize(new THREE.Vector3());
    const span = Math.max(size.x, size.y, size.z);
    const [horizontal, vertical] = axis === 'x' ? ['z', 'y'] : axis === 'y' ? ['x', 'z'] : ['x', 'y'];
    const width = Math.max(size[horizontal] * 1.12, span * 0.2);
    const height = Math.max(size[vertical] * 1.12, span * 0.2);
    this.clipSurface.scale.set(width, height, 1);
    this.clipSurface.quaternion.setFromUnitVectors(new THREE.Vector3(0, 0, 1), normal);
    this.clipArrow.position.set(width * 0.44, height * 0.44, 0).applyQuaternion(this.clipSurface.quaternion);
    this.clipArrow.setDirection(normal);
    this.clipArrow.setLength(span * 0.13, span * 0.04, span * 0.027);
  }

  fitAngleSine(aspect) {
    const vertical = THREE.MathUtils.degToRad(this.camera.fov) / 2;
    const horizontal = Math.atan(Math.tan(vertical) * aspect);
    return Math.sin(Math.min(vertical, horizontal));
  }

  setView(kind, direction = null) {
    if (this.modelBox.isEmpty()) return;
    this.keepFramed = true;
    const bounds = this.displayBounds();
    // A shared frame keeps both versions at the same scale, even if their sizes differ.
    if (this.peer) bounds.union(this.peer.displayBounds());
    const { center, radius } = bounds.getBoundingSphere(new THREE.Sphere());

    const dir = direction || (kind === 'fit'
      ? this.camera.position.clone().sub(this.controls.target).normalize()
      : (presetDirections[kind] || presetDirections.iso));
    const horizontal = new THREE.Vector3().crossVectors(this.camera.up, dir).normalize();
    const vertical = new THREE.Vector3().crossVectors(dir, horizontal);
    const tanVertical = Math.tan(THREE.MathUtils.degToRad(this.camera.fov) / 2);
    const tanHorizontal = tanVertical * this.camera.aspect;
    let dist = 0;
    for (const x of [bounds.min.x, bounds.max.x]) {
      for (const y of [bounds.min.y, bounds.max.y]) {
        for (const z of [bounds.min.z, bounds.max.z]) {
          const corner = new THREE.Vector3(x, y, z).sub(center);
          const projectedDistance = Math.max(
            Math.abs(corner.dot(horizontal)) / tanHorizontal,
            Math.abs(corner.dot(vertical)) / tanVertical
          );
          dist = Math.max(dist, corner.dot(dir) + projectedDistance * 1.16);
        }
      }
    }
    dist = Math.max(dist, radius * 1.1, 0.01);
    this.camera.near = Math.max(radius / 100, 0.001);
    this.camera.far = dist + radius * 30 + 1;
    this.controls.minDistance = Math.max(radius * 0.5, 0.001);
    this.controls.maxDistance = this.camera.far / 2;
    this.camera.position.copy(center).addScaledVector(dir, dist);
    this.controls.target.copy(center);
    this.camera.updateProjectionMatrix();
    this.controls.update();
  }

  clearMeasure() {
    this.measureGroup.traverse((node) => {
      node.geometry?.dispose();
      node.material?.dispose();
    });
    this.measureGroup.clear();
  }

  drawMeasure(pts) {
    this.clearMeasure();
    for (const p of pts) {
      const dot = new THREE.Mesh(
        new THREE.SphereGeometry(1.4, 16, 16),
        new THREE.MeshBasicMaterial({ color: this.palette.measure })
      );
      dot.position.copy(p);
      this.measureGroup.add(dot);
    }
    if (pts.length === 2) {
      const geo = new THREE.BufferGeometry().setFromPoints(pts);
      const line = new THREE.Line(geo, new THREE.LineBasicMaterial({ color: this.palette.measure }));
      this.measureGroup.add(line);
    }
  }
}

// Derive the active preset from the camera, so zooming and panning keep it.
const presetDirections = {
  iso: new THREE.Vector3(.46, -1, .87).normalize(),
  front: new THREE.Vector3(0, -1, .05).normalize(),
  top: new THREE.Vector3(0, -.01, 1).normalize(),
  right: new THREE.Vector3(1, 0, .05).normalize(),
};
const cameraAxis = new THREE.Vector3();
const presetButtons = document.querySelectorAll('[data-view]:not([data-view="fit"])');
function markPreset(camera) {
  camera.getWorldDirection(cameraAxis).negate();
  for (const button of presetButtons) {
    const active = String(cameraAxis.dot(presetDirections[button.dataset.view]) > .99999);
    if (button.getAttribute('aria-pressed') !== active) button.setAttribute('aria-pressed', active);
  }
}

const mainView = new CadViewport(el('mainBox'));
const comparison = setupVersionComparison(mainView, container => {
  const view = new CadViewport(container);
  // Drive both cameras from the viewport being dragged, without a feedback loop.
  view.controls.enableDamping = false;
  let interacting = false;
  view.controls.addEventListener('start', () => { interacting = true; });
  view.controls.addEventListener('end', () => { interacting = false; });
  view.controls.addEventListener('change', () => {
    const peer = view.peer;
    if (!interacting || !peer) return;
    peer.keepFramed = false;
    peer.camera.position.copy(view.camera.position);
    peer.controls.target.copy(view.controls.target);
    peer.controls.update();
  });
  return view;
}, showExplosionControls, editVersion);

function persistUiPreferences(partial) {
  fetch('/api/ui/preferences', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(partial),
  }).then((res) => (res.ok ? res.json() : null)).then((data) => {
    if (data?.ui && state.config) state.config.ui = data.ui;
  }).catch(() => {});
}

const themeController = setupTheme((palette, gridVisible) => {
  for (const view of comparison.allViews()) view.applyPalette(palette, gridVisible);
}, { onPersist: persistUiPreferences });

// ---------------------------------------------------------------------------
// UI Rendering & API Wiring
// ---------------------------------------------------------------------------
const quickFeedback = setupQuickFeedback(el('chatInput'));

function setBusy(message = '', { showPreview = false, allowSteer = false } = {}) {
  state.busy = Boolean(message);
  state.canSteer = Boolean(state.busy && allowSteer);
  el('busyText').textContent = message;
  el('busyIndicator').hidden = !state.busy;
  el('statusText').hidden = state.busy;
  const keepPreview = state.busy && showPreview && mainView.loadedUrl;
  const hint = el('busyHint');
  hint.hidden = !keepPreview;
  hint.textContent = keepPreview ? '正在显示更新前的模型' : '';
  for (const control of document.querySelectorAll('#newSessionBtn, #applyModelBtn, #recoveryBar button, #paramsList input, #attachImageBtn')) {
    control.disabled = state.busy;
  }
  const sendBtn = el('sendBtn');
  const chatInput = el('chatInput');
  const inputRow = chatInput?.closest('.chat-input-row');
  if (sendBtn) {
    sendBtn.disabled = state.busy && !state.canSteer;
    sendBtn.innerHTML = `<svg class="icon" aria-hidden="true"><use href="#ico-send"/></svg>${state.canSteer ? '中途反馈' : '发送'}`;
  }
  if (chatInput) {
    chatInput.placeholder = state.canSteer
      ? '建模进行中：可随时输入中途改进意见（例如“加厚到底座 18mm”、“颜色改成深灰”）…'
      : '描述想创建的模型，或输入修改意见…';
  }
  if (inputRow) inputRow.classList.toggle('steer-mode', state.canSteer);
  quickFeedback.hidden = !state.canSteer;
  updateDownloads();
  comparison.setBusy(state.busy);
  updateParameterActions();
}

const progressLabels = {
  received: '正在读取建模需求…',
  vision_extract: '正在从参考图提取三维造型特征…',
  clarify: '正在分析建模条件…',
  plan: '正在制定建模方案…',
  verify_gate: '正在执行复杂模型探针门禁…',
  read_doc: '正在查阅 SimpleCADAPI 文档…',
  list_ops: '正在查询 SimpleCADAPI 操作目录…',
  write_file: '正在编写零件 Notebook 模块…',
  read_file: '正在读取工作区模块…',
  list_files: '正在扫描工作区目录…',
  run_notebook: '正在运行 Notebook 单元测试（含缓存）…',
  render_preview: '正在渲染预览图并进行视觉自检…',
  submit_workspace: '正在封装产品包与装配体…',
  user_steer: '已收到中途改进意见…',
  steer_applied: '正在采纳中途改进意见并调整模型…',
  probe: '正在执行探针试算…',
  modify_params: '正在应用参数…',
  build: '正在生成几何模型…',
  validate: '正在校验模型…',
  visual_review: '正在进行视觉审图…',
  repair: '正在自动修复模型…',
  preview: '正在准备 3D 预览…',
};

const stepLabels = {
  received: '接收需求',
  vision_extract: '视觉识图',
  clarify: '需求分析',
  plan: '模型规划',
  verify_gate: 'Verify-First 门禁',
  read_doc: '查阅文档',
  list_ops: '查询目录',
  write_file: '写入模块',
  read_file: '读取模块',
  list_files: '扫描工作区',
  run_notebook: '运行 Notebook',
  render_preview: '渲染自检',
  submit_workspace: '提交工作区',
  user_steer: '中途反馈',
  steer_applied: '采纳反馈',
  probe: '几何探针',
  submit_model: '提交方案',
  build: '内核编译',
  validate: '几何校验',
  visual_review: '视觉审图',
  repair: '自动修复',
  modify_params: '参数重建',
  preview: '生成预览',
};

function formatElapsed(ms) {
  const sec = Math.max(0, Math.floor((ms || 0) / 1000));
  const m = String(Math.floor(sec / 60)).padStart(2, '0');
  const s = String(sec % 60).padStart(2, '0');
  return `${m}:${s}`;
}

function renderRunStepsHtml(steps, activeStage) {
  const pills = (steps || []).map((t) => {
    const label = stepLabels[t.action] || t.action || 'step';
    const badge = t.ok ? 'DONE' : 'FAIL';
    const cls = t.ok ? 'ok' : 'fail';
    const detail = t.detail ? ` · ${escapeHtml(t.detail)}` : '';
    const ms = Number.isFinite(t.latency_ms) ? `${t.latency_ms} ms` : '';
    return `<div class="run-step-pill ${cls}"><span class="run-step-cmd">&gt;_ ${escapeHtml(label)}${detail}</span><span class="run-step-meta">${ms}</span><span class="run-step-badge ${cls}">${badge}</span></div>`;
  });
  if (activeStage && activeStage !== 'preview') {
    const label = stepLabels[activeStage] || activeStage;
    pills.push(`<div class="run-step-pill run"><span class="run-step-cmd">&gt;_ ${escapeHtml(label)}…</span><span class="run-step-badge run">RUN</span></div>`);
  }
  return pills.join('');
}

function updateRunSteps(card, trace, stage) {
  const steps = card.trackSteps(trace);
  const details = card.querySelector('.run-steps');
  details.hidden = !steps.length;
  // Keep the details node in place. Rebuilding it every poll loses the
  // user's open/closed choice and focus while they are reading the trace.
  if (details.dataset.count !== String(steps.length) || details.dataset.stage !== (stage || '')) {
    const { heading, batches } = describeSteps(steps);
    details.dataset.count = String(steps.length);
    details.dataset.stage = stage || '';
    details.querySelector('summary span').textContent = heading;
    details.querySelector('summary small').textContent = batches;
    details.querySelector('.run-steps-body').innerHTML = renderRunStepsHtml(steps, stage);
  }
  return steps.length;
}

function createProgressCard(initialLabel) {
  const box = el('chatMessages');
  const card = document.createElement('div');
  card.className = 'run-card running';
  const startedAt = Date.now();
  card.trackSteps = trackRunSteps(state.snapshot?.trace);
  card.innerHTML = `
    <div class="run-card-head">
      <span class="run-dot" aria-hidden="true"></span>
      <span class="run-card-stage">${escapeHtml(initialLabel || '正在处理…')}</span>
      <span class="run-card-chars"></span>
      <span class="run-card-timer">00:00</span>
    </div>
    <details class="run-thinking" open>
      <summary>THINKING · 思考过程</summary>
      <div class="run-thinking-body">正在连接模型推理…</div>
    </details>
    <div class="run-steer-list"></div>
    <details class="run-steps" hidden>
      <summary><span></span><small></small></summary>
      <div class="run-steps-body"></div>
    </details>
    <div class="artifact-cards"></div>
  `;
  box.appendChild(card);
  box.scrollTop = box.scrollHeight;
  const timerId = setInterval(() => {
    const tEl = card.querySelector('.run-card-timer');
    if (tEl) tEl.textContent = formatElapsed(Date.now() - startedAt);
  }, 1000);
  card._timerId = timerId;
  card._startedAt = startedAt;
  return card;
}

function updateProgressCard(card, progress) {
  if (!card || !progress) return;
  const stageEl = card.querySelector('.run-card-stage');
  const charsEl = card.querySelector('.run-card-chars');
  const thinkBody = card.querySelector('.run-thinking-body');
  const steerEl = card.querySelector('.run-steer-list');
  const box = el('chatMessages');
  const follow = box.scrollHeight - box.scrollTop - box.clientHeight < 48;
  const label = progressLabels[progress.stage];
  if (stageEl && label) stageEl.textContent = label;
  if (charsEl) {
    charsEl.textContent = progress.stream_chars ? `已生成 ${progress.stream_chars} 字` : '';
  }
  if (thinkBody) {
    const nextText = (progress.thinking || '').trim() || (progress.stream_chars ? `模型已输出 ${progress.stream_chars} 字符，正在整理结构化 CAD 脚本…` : '模型正在思考几何规划与坐标基准…');
    if (thinkBody.textContent !== nextText) {
      thinkBody.textContent = nextText;
      thinkBody.scrollTop = thinkBody.scrollHeight;
    }
  }
  if (steerEl) {
    const msgs = progress.steering_messages || [];
    const sHtml = msgs.map((m) => `
      <div class="run-steer-item">
        <span>中途反馈：${escapeHtml(m.text)}</span>
        <span class="run-steer-badge ${m.applied ? 'applied' : ''}">${m.applied ? '已采纳' : '待读取'}</span>
      </div>`).join('');
    if (steerEl.dataset.key !== sHtml) {
      steerEl.dataset.key = sHtml;
      steerEl.innerHTML = sHtml;
    }
  }
  updateRunSteps(card, progress.trace, progress.stage);
  if (follow) box.scrollTop = box.scrollHeight;
}

function finalizeProgressCard(card, snap, failed, errMsg = '') {
  if (!card?.classList.contains('running')) return;
  if (card._timerId) {
    clearInterval(card._timerId);
    card._timerId = null;
  }
  const elapsed = formatElapsed(Date.now() - (card._startedAt || Date.now()));
  const timerEl = card.querySelector('.run-card-timer');
  if (timerEl) timerEl.textContent = elapsed;
  card.classList.remove('running');
  card.classList.add(failed ? 'fail' : 'done');
  for (const button of el('chatMessages').querySelectorAll('.steer-again')) {
    button.textContent = '填入';
    button.title = '追加到输入框';
  }
  for (const badge of card.querySelectorAll('.run-steer-badge:not(.applied)')) {
    badge.textContent = '未确认';
  }

  const details = card.querySelector('.run-thinking');
  if (details) details.open = false;

  const count = updateRunSteps(card, snap?.trace, null);
  delete card.trackSteps;
  const stageEl = card.querySelector('.run-card-stage');
  if (stageEl) {
    stageEl.textContent = failed
      ? `执行中断${errMsg ? '：' + errMsg : ''}`
      : `执行完成${count ? ' · 共 ' + count + ' 步' : ''}`;
  }

  const artBox = card.querySelector('.artifact-cards');
  if (artBox && !failed && snap?.status === 'model_ready') {
    renderExportCards(artBox, snap);
  }
}

const _liveStatusLabels = {
  writing: '编写中',
  written: '已编写',
  running: '运行中',
  passed: '已通过',
  failed: '报错',
  existing: '已有模块',
};

let codeRequest = 0;
async function loadWorkspaceCodeFile(relPath) {
  if (!state.sessionId || !relPath) return;
  const ticket = ++codeRequest;
  const current = () => codeRequest === ticket && state.codeActiveFile === relPath;
  const pre = el('codePre');
  pre.parentElement.scrollTop = pre.scrollLeft = 0;
  if (relPath === '__model_py__') {
    showSource(pre, state.snapshot?.model_py || '# 尚无生成的脚本');
    return;
  }
  showSource(pre, '# 正在读取模块…');
  const encoded = relPath.split('/').map(encodeURIComponent).join('/');
  try {
    const res = await fetch(`/api/session/${state.sessionId}/workspace/${encoded}`, { cache: 'no-store' });
    if (!res.ok) throw new Error();
    const data = await res.json();
    if (current()) showSource(pre, data.content || '# 文件为空');
  } catch {
    if (current()) showSource(pre, '# 读取失败，点击文件标签重试。');
  }
}

function selectCodeFile(files, path, includeModelPy) {
  state.codeAutoFollow = false;
  state.codeActiveFile = path;
  renderCodeFileTabs(files, path, { includeModelPy });
  loadWorkspaceCodeFile(path);
}

function renderCodeFileTabs(files, activeFile, { includeModelPy = false } = {}) {
  const bar = el('codeFileTabs');
  if (!bar) return;
  const entries = [];
  if (includeModelPy) entries.push({ path: '__model_py__', label: 'model.py', status: 'passed' });
  for (const f of files || []) {
    if (f?.path) entries.push({ path: f.path, label: f.path, status: f.status || '' });
  }
  bar.hidden = entries.length === 0;
  if (!entries.length) {
    delete bar.dataset.sig;
    bar.replaceChildren();
    return;
  }
  const sig = JSON.stringify([entries.map((e) => [e.path, e.status]), activeFile]);
  if (bar.dataset.sig === sig) return;
  bar.dataset.sig = sig;
  const hadFocus = bar.contains(document.activeElement);
  bar.replaceChildren();
  for (const entry of entries) {
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'code-file-tab' + (entry.path === activeFile ? ' active' : '');
    btn.role = 'tab';
    btn.setAttribute('aria-selected', String(entry.path === activeFile));
    if (entry.status) {
      const dot = document.createElement('span');
      dot.className = `code-file-dot ${entry.status}`;
      btn.appendChild(dot);
    }
    btn.appendChild(document.createTextNode(entry.label));
    btn.onclick = () => selectCodeFile(files, entry.path, includeModelPy);
    bar.appendChild(btn);
  }
  const active = bar.querySelector('.active');
  if (hadFocus) active?.focus({ preventScroll: true });
  active?.scrollIntoView({ block: 'nearest', inline: 'nearest' });
  for (const row of el('partsList').querySelectorAll('.live-part-row')) {
    row.setAttribute('aria-pressed', String(row.dataset.file === activeFile));
  }
}

function renderLivePartsPanel(progress) {
  const files = progress?.live_workspace_files || [];
  if (!files.length) return;
  const box = el('partsList');
  const passedCount = files.filter((f) => f.status === 'passed').length;
  const parts = progress.live_parts || [];
  const livePartsCount = parts.length;
  const errors = new Map(files.filter(f => f.status === 'failed')
    .map(f => [f.path, moduleError(f, progress.trace || [])]));
  const sig = JSON.stringify([files, livePartsCount, progress.live_preview_rev, [...errors]]);
  if (box.dataset.liveSig === sig) return;
  box.dataset.liveSig = sig;
  const expanded = new Set([...box.querySelectorAll('details[open]')].map(d => d.dataset.file));
  const scroll = box.scrollTop;
  box.replaceChildren();

  const banner = document.createElement('div');
  banner.className = 'live-parts-banner';
  banner.innerHTML = `<span>实时模块构建 · ${passedCount}/${files.length} 通过</span><small>${livePartsCount ? `${livePartsCount} 个 3D 部件` : '点击行查代码'}</small>`;
  box.appendChild(banner);

  for (const f of files) {
    const row = document.createElement('button');
    row.type = 'button';
    row.className = 'live-part-row';
    row.dataset.file = f.path;
    row.setAttribute('aria-pressed', String(f.path === state.codeActiveFile));
    const kindTag = (f.kind || 'module').toLowerCase();
    const st = f.status || 'written';
    const error = errors.get(f.path);
    const meta = [kindTag === 'assembly' ? '装配体' : kindTag === 'part' ? '零件' : '模块'];
    if (Number.isFinite(f.size)) meta.push(`${f.size} B`);
    if (st === 'passed' && Number.isFinite(f.volume)) meta.push(`${f.volume.toFixed(0)} mm³`);
    row.innerHTML = `
      <span class="live-part-main">
        <span class="live-swatches" aria-hidden="true"></span>
        <span class="live-facts">
          <span class="live-part-name">${escapeHtml(f.path)}</span>
          <small>${meta.join(' · ')}</small>
        </span>
      </span>
      <span class="live-status-pill ${escapeHtml(st)}">${escapeHtml(_liveStatusLabels[st] || st)}</span>
    `;
    const colors = moduleColors(f, parts);
    for (const color of colors.length ? colors : ['var(--panel-alt)']) {
      const swatch = document.createElement('i');
      swatch.style.backgroundColor = color;
      row.querySelector('.live-swatches').append(swatch);
    }
    row.title = error || f.path + ' · 查看代码';
    row.onclick = () => {
      document.querySelector('.tab-btn[data-tab="code"]')?.click();
      selectCodeFile(files, f.path, false);
    };
    box.appendChild(row);
    if (error) {
      const details = document.createElement('details');
      details.className = 'live-error';
      details.dataset.file = f.path;
      details.open = expanded.has(f.path);
      details.innerHTML = '<summary>错误摘要</summary><pre></pre>';
      details.querySelector('pre').textContent = error;
      box.append(details);
    }
  }
  box.scrollTop = scroll;
}

async function requestModel(action, body, { card = null } = {}) {
  const url = `/api/session/${state.sessionId}`;
  const operationId = crypto.randomUUID();
  const controller = new AbortController();
  let timer;
  let lastLiveRev = 0;
  let lastLiveFile, lastLiveCode;
  const poll = async () => {
    try {
      const res = await fetch(`${url}/progress`, { signal: controller.signal, cache: 'no-store' });
      if (res.ok) {
        const progress = await res.json();
        if (!controller.signal.aborted && progress.operation_id === operationId) {
          const label = progressLabels[progress.stage];
          if (label && el('busyText').textContent !== label) el('busyText').textContent = label;
          renderTrace(progress.trace);
          if (card) updateProgressCard(card, progress);
          if (action === 'chat') {
            renderLivePartsPanel(progress);
            const wsFiles = progress.live_workspace_files || [];
            const path = progress.live_code_file;
            if (state.codeAutoFollow && path) state.codeActiveFile = path;
            if (path && path === state.codeActiveFile &&
                (path !== lastLiveFile || progress.live_code !== lastLiveCode)) {
              lastLiveFile = path;
              lastLiveCode = progress.live_code || '';
              // The server caps inline source at its last 16,000 characters.
              // Read long files in full so line numbers match traceback lines.
              if (lastLiveCode.length >= 16000) loadWorkspaceCodeFile(path);
              else {
                codeRequest++;
                showSource(el('codePre'), lastLiveCode || '# 文件为空');
              }
            }
            renderCodeFileTabs(wsFiles, state.codeActiveFile, { includeModelPy: false });
            if (progress.live_model_url && progress.live_preview_rev > lastLiveRev) {
              lastLiveRev = progress.live_preview_rev;
              const revUrl = `${progress.live_model_url}?rev=${lastLiveRev}`;
              const partCnt = (progress.live_parts || []).length;
              mainView.loadUrl(revUrl, lastLiveRev === 1).then(() => {
                if (controller.signal.aborted) return;
                refreshClip();
                el('emptyOverlay').classList.add('hidden');
                markPreset(mainView.camera);
                el('mainLabel').style.display = 'block';
                el('mainLabel').textContent = `实时预览 · 已生成 ${partCnt || 1} 个部件`;
              }).catch(() => {});
            }
          }
        }
      }
    } catch {
      // A transient progress request failure leaves the modeling request running.
    }
    if (!controller.signal.aborted) timer = setTimeout(poll, 400);
  };
  timer = setTimeout(poll, 200);
  try {
    const res = await fetch(`${url}/${action}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ ...body, operation_id: operationId, expected_version: state.snapshot?.version }),
    });
    const snap = await res.json();
    if (!res.ok) throw new Error(snap.detail || '建模请求失败');
    return snap;
  } finally {
    clearTimeout(timer);
    controller.abort();
  }
}

function renderTrace(trace = []) {
  const traceList = el('traceList');
  const html = trace.map((step) => `
    <div class="trace-item ${step.ok ? '' : 'fail'}">
      <div class="trace-head">
        <span>#${escapeHtml(step.step ?? '')} ${escapeHtml(step.action || '')}</span>
        <span>${step.latency_ms ? escapeHtml(step.latency_ms) + ' ms' : ''}</span>
      </div>
      <div class="trace-detail">${escapeHtml(step.detail || '')}</div>
    </div>`).join('');
  if (traceList.dataset.renderedTrace === html) return;
  const nearBottom = traceList.scrollHeight - traceList.scrollTop - traceList.clientHeight < 48;
  traceList.dataset.renderedTrace = html;
  if (html) traceList.innerHTML = html;
  else traceList.textContent = '尚无执行轨迹。';
  if (state.busy && nearBottom) traceList.scrollTop = traceList.scrollHeight;
}

function openImageLightbox(src, title = '参考图') {
  const preview = el('viewsDialog');
  if (!preview || !src) return;
  el('viewsTitle').textContent = title;
  preview.querySelector('img').src = src;
  preview.showModal();
}

function appendChat(role, text, isErr = false, { record = true, badge = '', images = null } = {}) {
  const box = el('chatMessages');
  const div = document.createElement('div');
  div.className = `msg ${role}${isErr ? ' err' : ''}${badge ? ' steer' : ''}`;
  if (images?.length) {
    const gallery = document.createElement('div');
    gallery.className = 'msg-images';
    for (const img of images) {
      const src = img?.url || img?.data_url;
      if (!src) continue;
      const pic = document.createElement('img');
      pic.src = src;
      pic.alt = img.name || '参考图';
      pic.title = `点击查看大图：${img.name || '参考图'}`;
      pic.loading = 'lazy';
      pic.onclick = () => openImageLightbox(src, `参考图 · ${img.name || 'input'}`);
      gallery.appendChild(pic);
    }
    if (gallery.children.length) div.appendChild(gallery);
  }
  if (badge) {
    const tag = document.createElement('span');
    tag.className = 'steer-tag';
    tag.textContent = badge;
    div.appendChild(tag);
    div.appendChild(document.createTextNode(text));
    const repeat = document.createElement('button');
    repeat.className = 'steer-again';
    repeat.type = 'button';
    const running = box.querySelector('.run-card.running');
    repeat.textContent = running ? '重发' : '填入';
    repeat.title = running ? '再次发送这条中途反馈' : '追加到输入框';
    repeat.onclick = async () => {
      if (!running?.classList.contains('running') || !state.canSteer) {
        addFeedback(el('chatInput'), text);
        return;
      }
      repeat.disabled = true;
      try { await sendSteering(text, { retry: true }); }
      finally { repeat.disabled = false; }
    };
    div.appendChild(repeat);
  } else {
    const body = document.createElement('div');
    body.textContent = text;
    div.appendChild(body);
  }
  box.appendChild(div);
  box.scrollTop = box.scrollHeight;
  if (record) saveChatMessage(state.snapshot?.run_id || state.sessionId, role, badge ? `[${badge}] ${text}` : text, isErr, images);
}

function replyText(snap) {
  const message = snap.message || '';
  if (snap.status !== 'model_ready' || !snap.artifacts?.step) return message;
  return message.replace(/\s*STEP:\s+[^\r\n]*model\.step；截图:\s+[^\r\n]*viewport\.png\s*$/u, '');
}

function renderSnapshot(snap, { fitCamera = true, preserveDraft = false } = {}) {
  const changedSession = state.sessionId !== snap.session_id;
  const changedVersion = changedSession || state.snapshot?.version !== snap.version;
  if (changedSession) state.versionDrafts.clear();
  if (changedVersion && !preserveDraft) {
    state.parameterDrafts.clear();
    el('paramFeedback').textContent = '';
  }
  snap = describeModel(snap);
  titleForModel(snap);
  const current = snap.versions?.find(v => v.version === snap.version);
  state.snapshot = snap;
  state.sessionId = snap.session_id;

  // Topbar status
  const ver = snap.version || 0;
  el('versionPill').textContent = `v${ver}${snap.repair_count ? ` · 修复 ${snap.repair_count} 次` : ''}`;
  const statusLabels = { idle: '就绪', model_ready: '模型已就绪', need_clarification: '待补充需求', failed: '生成失败' };
  el('statusText').textContent = statusLabels[snap.status] || '就绪';

  const llmPill = el('modelBtn');
  if (snap.llm?.using_mock) {
    llmPill.className = 'pill btn-pill mock';
    llmPill.textContent = '● Mock（离线）';
  } else if (snap.llm) {
    llmPill.className = 'pill btn-pill live';
    llmPill.textContent = `● ${snap.llm.label} · ${snap.llm.model}`;
  }

  // Downloads & compare
  updateDownloads();
  comparison.setSnapshot(snap, state.busy);

  // Recovery bar
  el('recoveryBar').classList.toggle('visible', snap.status === 'failed');

  // Trace
  renderTrace(snap.trace);

  // Validation
  const valBox = el('validationBox');
  if (snap.validation) {
    const v = snap.validation;
    const rows = (v.checks || [])
      .map(
        (c) => `
      <tr>
        <td><code>${escapeHtml(c.id)}</code></td>
        <td>${escapeHtml(c.expected)}</td>
        <td>${escapeHtml(typeof c.actual === 'number' ? c.actual.toFixed(3) : c.actual)}</td>
        <td>${c.tol != null ? '±' + escapeHtml(c.tol) : '—'}</td>
        <td>${c.ok ? '✅' : '❌'}</td>
      </tr>`
      )
      .join('');
    const assumptions = (snap.plan?.assumptions || [])
      .map((a) => `<li>${escapeHtml(a)}</li>`)
      .join('');
    valBox.innerHTML = `
      <div style="font-weight:700; margin-bottom:8px;">
        ${v.passed ? '校验全部通过' : '❌ 校验未通过'}（${v.runtime_ms} ms）
      </div>
      <table class="val-table">
        <thead><tr><th>检查项</th><th>期望</th><th>实测</th><th>容差</th><th>结果</th></tr></thead>
        <tbody>${rows}</tbody>
      </table>
      ${assumptions ? `<div style="margin-top:10px; font-weight:600;">假设</div><ul style="padding-left:18px; margin:4px 0;">${assumptions}</ul>` : ''}
      ${snap.artifacts?.views_4panel ? `<div style="margin-top:10px; font-weight:600;">四视图 BREP 检查图</div><img src="${escapeHtml(snap.artifacts.views_4panel)}" alt="4视图" style="width:100%; border-radius:8px; border:1px solid var(--border); margin-top:6px;" />` : ''}
      ${snap.error_log ? `<div style="margin-top:10px; font-weight:600; color:var(--err);">stderr</div><pre class="code-pre" style="margin-top:4px;">${escapeHtml(snap.error_log)}</pre>` : ''}
    `;
  } else {
    valBox.textContent = '尚无校验报告。';
  }

  // Code
  const pyFiles = (snap.workspace_files || []).filter((f) => String(f.path || '').endsWith('.py'));
  state.codeAutoFollow = false;
  state.codeActiveFile = '__model_py__';
  renderCodeFileTabs(pyFiles, '__model_py__', { includeModelPy: true });
  codeRequest++;
  showSource(el('codePre'), snap.model_py || '# 尚无生成的脚本');

  // Parts Table
  delete el('partsList').dataset.liveSig;
  renderPartsTable(snap.parts || []);
  renderParamSliders();

  // HUD + 3D Viewport
  if (snap.status === 'failed' && mainView.loadedUrl && !changedSession) return;
  if (changedSession && mainView.explodeFactor) updateExplosion(0);
  if (snap.model_url) {
    if (!mainView.loadedUrl) el('viewportStatus').textContent = '正在载入 3D 模型…';
    if (mainView.loadedUrl !== snap.model_url) el('clearMeasureBtn').click();
    const mainPreview = mainView.loadUrl(snap.model_url, fitCamera).then(() => {
      if (state.snapshot !== snap) return;
      if (mainView.partMeshes.length < 2 && mainView.explodeFactor) updateExplosion(0);
      showExplosionControls();
      showMotionControls(snap);
      el('emptyOverlay').classList.add('hidden');
      markPreset(mainView.camera);
      el('mainLabel').style.display = 'block';
      const previous = snap.versions?.filter(item => item.version < snap.version).at(-1);
      const origin = current?.parent_version;
      el('mainLabel').textContent = `当前版本 v${snap.version}` +
        (origin && origin !== previous?.version ? ` · 基于 v${origin}` : '');
      if (changedVersion && snap.status === 'model_ready') {
        const parent = origin ? snap.versions.find(v => v.version === origin) : previous;
        const changes = parameterChanges(parent?.params, current?.params, snap.param_specs);
        mainView.renderer.render(mainView.scene, mainView.camera);
        appendVersionCard(el('chatMessages'), snap, el('modelName').textContent, changes, mainView.renderer.domElement);
      }
    }).catch(() => {
      if (state.snapshot !== snap) return;
      el('emptyOverlay').classList.toggle('hidden', Boolean(mainView.loadedUrl));
      el('viewportStatus').textContent = '3D 预览载入失败';
      el('statusText').textContent = mainView.loadedUrl ? '新版预览载入失败 · 显示更新前的模型' : '3D 预览载入失败';
    });
    const ms = snap.metrics_summary;
    if (ms && ms.bbox) {
      const b = ms.bbox;
      const dx = (b[3] - b[0]).toFixed(1);
      const dy = (b[4] - b[1]).toFixed(1);
      const dz = (b[5] - b[2]).toFixed(1);
      const vol = ms.volume ? Math.round(ms.volume).toLocaleString('zh-CN') : '—';
      el('hudBox').style.display = 'block';
      const dimensions = document.createElement('span');
      dimensions.textContent = `包围盒  ${dx} × ${dy} × ${dz} mm`;
      const volume = document.createElement('span');
      volume.textContent = `体积  ${vol} mm³`;
      el('hudBox').replaceChildren(dimensions, volume);
    } else {
      el('hudBox').style.display = 'none';
    }
    return mainPreview;
  } else {
    mainView.loadUrl(null);
    showExplosionControls();
    showMotionControls(null);
    el('clearMeasureBtn').click();
    el('viewportStatus').textContent = '暂无模型';
    el('emptyOverlay').classList.remove('hidden');
    el('mainLabel').style.display = 'none';
    el('hudBox').style.display = 'none';
  }
}

function renderPartsTable(parts) {
  const box = el('partsList');
  const specs = state.snapshot?.param_specs || [];
  state.partGroups = collectPartGroups(parts, specs.some((spec) => spokeParameter.test(spec.key)));
  for (const key of state.selectedPartGroups) {
    if (!state.partGroups.has(key)) state.selectedPartGroups.delete(key);
  }
  if (!parts.length) {
    box.innerHTML = '<div style="padding:12px; color:var(--muted);">生成模型后显示主要部件；点击行可在 3D 中高亮并筛选参数。</div>';
    syncPartSelection();
    return;
  }
  if (!parts.some((p) => p.id === state.selectedPartId)) {
    state.selectedPartId = '__all__';
  }
  const scrollTop = box.scrollTop;
  box.replaceChildren();
  const overall = parts.find((part) => part.id === '__all__');
  if (overall) box.appendChild(partRow(overall));
  const spokeGroups = [...state.partGroups.values()].filter((g) => g.side);
  if (spokeGroups.length > 1) {
    const allSpokes = document.createElement('div');
    allSpokes.className = 'part-group-actions';
    allSpokes.appendChild(groupSelectButton(spokeGroups.map((g) => g.key), '辐条'));
    box.appendChild(allSpokes);
  }

  const groupedIds = new Set();
  for (const group of state.partGroups.values()) {
    const section = document.createElement('div');
    section.className = 'part-selection-group';
    const head = document.createElement('div');
    head.className = 'part-group-head';
    const body = document.createElement('div');
    body.className = 'part-group-members';
    const expand = document.createElement('button');
    expand.type = 'button';
    expand.className = 'part-group-expand';
    addGroupIcon(expand, group.label, group.fused ? '轮组一体' : `${group.parts.length} 件`);
    const expanded = state.expandedPartGroups.has(group.key);
    expand.setAttribute('aria-expanded', String(expanded));
    body.hidden = !expanded;
    expand.onclick = () => {
      body.hidden = !body.hidden;
      expand.setAttribute('aria-expanded', String(!body.hidden));
      if (body.hidden) state.expandedPartGroups.delete(group.key);
      else state.expandedPartGroups.add(group.key);
    };
    head.append(expand, groupSelectButton([group.key], group.label));
    for (const part of group.parts) {
      groupedIds.add(part.id);
      body.appendChild(partRow(part));
    }
    section.append(head, body);
    box.appendChild(section);
  }
  for (const part of parts) {
    if (part.id !== '__all__' && !groupedIds.has(part.id)) box.appendChild(partRow(part));
  }
  box.scrollTop = scrollTop;
  syncPartSelection();
}

function groupSelectButton(keys, label) {
  const button = document.createElement('button');
  button.type = 'button';
  button.className = 'sm part-group-select';
  button.dataset.partGroups = JSON.stringify(keys);
  button.dataset.selectionLabel = label;
  button.onclick = () => {
    const allSelected = keys.every((key) => state.selectedPartGroups.has(key));
    state.selectedPartId = '__all__';
    // Switch between keyboard families. Front/rear spokes can still be combined.
    if (keys.some((key) => state.partGroups.get(key).family)) state.selectedPartGroups.clear();
    for (const key of keys) {
      if (allSelected) state.selectedPartGroups.delete(key);
      else state.selectedPartGroups.add(key);
    }
    syncPartSelection();
    el('paramScroll').scrollTop = 0;
    renderParamSliders();
  };
  return button;
}

function partRow(p) {
  const row = document.createElement('button');
  row.type = 'button';
  row.className = 'part-row';
  row.dataset.partId = p.id;
  if (p.note) row.title = p.note;
  const volume = p.note?.match(/\(V=([^)]*)\)$/);
  const redundant = volume && p.note.startsWith(p.name);
  if (redundant) row.classList.add('compact-part');
  const rgb = p.color && p.color.length === 3
    ? `rgb(${Math.round(p.color[0] * 255)}, ${Math.round(p.color[1] * 255)}, ${Math.round(p.color[2] * 255)})`
    : 'var(--muted)';
  row.innerHTML = `
    <span class="part-main">
      <span class="color-dot" style="background:${rgb};"></span>
      <span class="part-copy">
        <span class="part-name">${escapeHtml(p.name)}</span>
        <span class="part-meta">${escapeHtml(redundant ? volume[1] + ' mm³' : p.note || p.op || '')}</span>
      </span>
    </span>
    <span class="badge ${p.kind === '独立部件' ? 'ind' : ''}">${escapeHtml(p.kind)}</span>
  `;
  row.onclick = () => {
    state.selectedPartId = p.id;
    state.selectedPartGroups.clear();
    syncPartSelection();
    el('paramScroll').scrollTop = 0;
    renderParamSliders();
  };
  return row;
}

function syncPartSelection() {
  const ids = selectedPartIds();
  for (const row of el('partsList').querySelectorAll('[data-part-id]')) {
    const selected = ids.has(row.dataset.partId) || (!ids.size && row.dataset.partId === '__all__');
    row.classList.toggle('selected', selected);
    row.setAttribute('aria-pressed', String(selected));
  }
  for (const button of el('partsList').querySelectorAll('[data-part-groups]')) {
    const selected = JSON.parse(button.dataset.partGroups).every((key) => state.selectedPartGroups.has(key));
    const action = selected ? '取消选择' : '全选';
    const label = `${action}${button.dataset.selectionLabel}`;
    button.setAttribute('aria-pressed', String(selected));
    button.setAttribute('aria-label', label);
    button.textContent = button.parentElement.classList.contains('part-group-head') ? action : label;
  }
  const cite = el('citePartBtn');
  cite.style.display = ids.size ? 'inline-flex' : 'none';
  cite.textContent = state.selectedPartGroups.size ? '引用所选部件' : '引用部件';
  const clear = el('clearSelection');
  clear.hidden = !ids.size;
  const description = state.selectedPartGroups.size
    ? Array.from(state.selectedPartGroups, key => state.partGroups.get(key).label).join('、')
    : state.snapshot?.parts?.find(part => part.id === state.selectedPartId)?.name;
  clear.querySelector('span').textContent = ids.size ? '已选 ' + (description || '部件') + (ids.size > 1 ? ' × ' + ids.size : '') : '';
  mainView.applyHighlight(ids);
}

const renderParamPanel = setupParamPanel({
  list: el('paramsList'), search: el('paramSearch'), count: el('paramCount'), scroll: el('paramScroll'),
});

function updateParameterActions(showFeedback = false) {
  const drafts = state.parameterDrafts;
  const invalid = invalidParameter(state.snapshot?.param_specs || [], drafts);
  el('applyParamsBtn').disabled = state.busy || !drafts.size || Boolean(invalid);
  el('resetParamsBtn').disabled = state.busy || !drafts.size;
  if (showFeedback) {
    el('paramFeedback').textContent = invalid
      ? `「${invalid.label}」请输入 ${invalid.min} 到 ${invalid.max} 之间的${invalid.unit === '个' ? '整数' : '数值'}。`
      : drafts.size ? `共 ${drafts.size} 项修改，按回车全部应用并生成新版本。` : '';
  }
}

function renderParamSliders() {
  const snap = state.snapshot;
  const scopeKey = JSON.stringify([state.sessionId, state.selectedPartId, ...state.selectedPartGroups]);
  if (!snap || !snap.param_specs || !snap.param_specs.length) {
    renderParamPanel([], scopeKey, null, '暂无可调参数。');
    el('paramHint').textContent = '生成模型后可在这里调整尺寸。';
    updateParameterActions();
    return;
  }
  const selected = (snap.parts || []).find((p) => p.id === state.selectedPartId);
  const allowedKeys = selected && selected.params ? new Set(selected.params) : null;
  const selectedGroups = [...state.selectedPartGroups].map((key) => state.partGroups.get(key));
  const specs = selectedGroups.length
    ? parametersForGroups(snap.param_specs, selectedGroups)
    : snap.param_specs.filter((spec) => !allowedKeys || allowedKeys.has(spec.key));
  const hint = el('paramHint');
  if (selectedGroups.length) {
    const names = selectedGroups.map((group) => group.label).join('、');
    const fused = selectedGroups.some((group) => group.fused);
    const sharedSpokes = selectedGroups.every((group) => group.side)
      && specs.some((spec) => !spec.key.match(spokeParameter)[1]);
    const scope = selectedGroups[0].family ? `已全选 ${selectedGroups[0].parts.length} 个${names}` : `已选${names}`;
    hint.textContent = `${scope} · ${specs.length} 项共用参数`
      + (fused ? '。一体式轮组会整体高亮' : '') + (sharedSpokes ? '。前后轮共用的参数会一起更新' : '');
  } else if (selected && selected.id !== '__all__') {
    const family = selected.family && state.partGroups.get('name:' + selected.family);
    const shared = family && parametersForGroups(snap.param_specs, [family]).length;
    hint.textContent = `「${selected.name}」· ${specs.length} 项参数`
      + (shared ? `。共用参数会同时修改全部 ${family.parts.length} 个${family.label}。` : '');
  } else {
    hint.textContent = '回车或点击「应用参数」可合并修改，生成新版本。';
  }

  const emptyText = selectedGroups.length
    ? '这些部件暂无可统一调节的参数，可以引用所选部件后用对话修改。'
    : '该部件暂无可调参数，可在对话中引用部件提出修改。';
  renderParamPanel(specs, scopeKey, (spec) => {
    const pending = state.parameterDrafts.get(spec.key);
    const name = spec.unit ? `${spec.label}（${spec.unit}）` : spec.label;
    const item = document.createElement('div');
    item.className = 'param-item';
    item.classList.toggle('is-draft', pending !== undefined);
    item.innerHTML = `
      <div class="param-top">
        <span class="param-key" title="${escapeHtml(spec.key)}">${escapeHtml(spec.label)}</span>
        <div class="param-value">
          <input class="param-num" type="number" aria-label="${escapeHtml(name)}" min="${spec.min}" max="${spec.max}" step="${spec.unit === '个' ? 1 : 'any'}" />
          ${spec.unit ? `<span class="param-unit" aria-hidden="true">${escapeHtml(spec.unit)}</span>` : ''}
        </div>
      </div>
      <input class="param-range" type="range" aria-label="${escapeHtml(name)} 滑条" min="${spec.unit === '个' ? Math.ceil(spec.min) : spec.min}" max="${spec.unit === '个' ? Math.floor(spec.max) : spec.max}" step="${spec.unit === '个' ? 1 : spec.step}" />
    `;
    if (spec.key === 'key_gap' && spec.group === '键帽' && snap.plan?.params?.pitch != null) {
      const tip = document.createElement('span');
      tip.className = 'param-tip';
      tip.textContent = '间隙越小，键帽越宽。长键保留原有宽度差。';
      item.appendChild(tip);
    }
    const numInput = item.querySelector('.param-num');
    const rangeInput = item.querySelector('.param-range');
    numInput.disabled = rangeInput.disabled = state.busy;
    numInput.value = pending ?? String(spec.value);
    const valid = validParameterValue(spec, numInput.value);
    rangeInput.value = valid ? numInput.value : spec.value;
    numInput.setAttribute('aria-invalid', String(!valid));

    setFill(rangeInput);
    const stageValue = () => {
      setFill(rangeInput);
      const raw = numInput.value;
      const inRange = validParameterValue(spec, raw);
      numInput.setAttribute('aria-invalid', String(!inRange));
      if (inRange && Number(raw) === spec.value) {
        state.parameterDrafts.delete(spec.key);
      } else {
        state.parameterDrafts.set(spec.key, raw);
      }
      item.classList.toggle('is-draft', state.parameterDrafts.has(spec.key));
      updateParameterActions(true);
    };

    rangeInput.addEventListener('input', () => {
      numInput.value = rangeInput.value;
      stageValue();
    });
    numInput.addEventListener('input', () => {
      if (validParameterValue(spec, numInput.value)) rangeInput.value = numInput.value;
      stageValue();
    });
    numInput.title = '按回车应用所有修改并生成新版本';
    numInput.addEventListener('keydown', (event) => {
      if (event.key !== 'Enter' || event.isComposing || event.keyCode === 229 || event.repeat) return;
      event.preventDefault();
      applyParameterDrafts();
    });
    return item;
  }, emptyText);
  updateParameterActions();
}

async function applyParameterDrafts() {
  if (el('applyParamsBtn').disabled || !state.sessionId) return;
  const changes = (state.snapshot.param_specs || [])
    .filter((spec) => state.parameterDrafts.has(spec.key));
  if (!changes.length) return;
  const patch = Object.fromEntries(changes.map((spec) => [spec.key, Number(state.parameterDrafts.get(spec.key))]));
  const descriptions = changes.map((spec) => `${spec.label} ${patch[spec.key]}${spec.unit ? ` ${spec.unit}` : ''}`);
  setBusy('正在重建模型…', { showPreview: true });
  el('paramFeedback').textContent = `正在应用 ${changes.length} 项参数…`;
  try {
    const snap = await requestModel('params', { patch });
    const failed = snap.status === 'failed';
    appendChat('agent', `调整${descriptions.join('、')}\n${replyText(snap)}`, failed);
    if (!failed) {
      state.parameterDrafts.clear();
      if (snap.model_url !== mainView.loadedUrl) setBusy('正在加载新预览…', { showPreview: true });
    }
    await renderSnapshot(snap, { fitCamera: false, preserveDraft: failed });
    el('paramFeedback').textContent = failed ? '重建失败，已保留修改。请查看校验。' : `已应用 ${changes.length} 项参数。`;
  } catch (err) {
    appendChat('agent', `参数修改失败：${err.message}`, true);
    el('paramFeedback').textContent = '参数请求失败，已保留修改。可再次点击「应用参数」。';
  } finally {
    setBusy();
  }
}

async function sendSteering(msg, { retry = false } = {}) {
  if (!msg || !state.sessionId || !state.canSteer) return;
  const input = el('chatInput');
  const session = state.sessionId;
  const currentCard = el('chatMessages').querySelector('.run-card.running');
  if (!retry) {
    if (el('sendBtn').disabled) return;
    el('sendBtn').disabled = true;
  }
  try {
    const res = await fetch(`/api/session/${state.sessionId}/steer`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ message: msg }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || '中途反馈发送失败');
    if (state.sessionId !== session) return;
    if (!retry && input.value.trim() === msg) input.value = '';
    appendChat('user', msg, false, { badge: '中途意见' });
    if (currentCard?.classList.contains('running')) el('busyText').textContent = '已发送中途意见，等待处理…';
  } catch (err) {
    if (state.sessionId === session) appendChat('agent', `中途反馈未送达：${err.message}`, true, { record: false });
  } finally {
    if (!retry && currentCard?.classList.contains('running') && state.canSteer) el('sendBtn').disabled = false;
  }
}

function renderPendingImages() {
  const box = el('chatImagePreview');
  if (!box) return;
  box.hidden = !state.pendingImages.length;
  box.replaceChildren();
  state.pendingImages.forEach((img, idx) => {
    const chip = document.createElement('div');
    chip.className = 'chat-image-chip';
    const thumb = document.createElement('img');
    thumb.src = img.data_url;
    thumb.alt = img.name;
    thumb.title = `点击查看大图：${img.name}`;
    thumb.onclick = () => openImageLightbox(img.data_url, `参考图 · ${img.name}`);
    const name = document.createElement('span');
    name.textContent = img.name;
    const rm = document.createElement('button');
    rm.type = 'button';
    rm.className = 'chat-image-remove';
    rm.setAttribute('aria-label', '移除参考图');
    rm.textContent = '×';
    rm.onclick = () => {
      state.pendingImages.splice(idx, 1);
      renderPendingImages();
    };
    chip.append(thumb, name, rm);
    box.appendChild(chip);
  });
}

async function addPendingImages(fileList) {
  for (const file of Array.from(fileList || [])) {
    if (state.pendingImages.length >= 4) break;
    if (!/^image\/(png|jpeg|webp)$/i.test(file.type || '')) continue;
    if (file.size > 5 * 1024 * 1024) continue;
    const data_url = await new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(String(reader.result || ''));
      reader.onerror = () => reject(reader.error);
      reader.readAsDataURL(file);
    }).catch(() => '');
    if (data_url) state.pendingImages.push({ name: file.name || 'image.png', data_url });
  }
  renderPendingImages();
}

async function sendChat(text) {
  const raw = (text || '').trim();
  const images = state.busy ? [] : state.pendingImages.slice();
  const msg = raw || (images.length ? '请根据上传的参考图创建对应的三维参数化 CAD 模型。' : '');
  if (!msg) return;
  if (state.busy) {
    if (state.canSteer) return sendSteering(msg);
    return;
  }
  state.pendingImages = [];
  renderPendingImages();
  state.codeActiveFile = null;
  state.codeAutoFollow = true;
  setBusy('正在建模…', { showPreview: true, allowSteer: true });
  let card = null;
  try {
    if (!state.sessionId) await initSession();
    appendChat('user', msg, false, { images });
    el('chatInput').value = '';
    card = createProgressCard('正在读取建模需求…');
    const body = images.length ? { message: msg, images } : { message: msg };
    const snap = await requestModel('chat', body, { card });
    if (images.length && Array.isArray(snap.input_images) && snap.input_images.length) {
      saveChatMessage.attachImages?.(snap.run_id || state.sessionId, snap.input_images.slice(-images.length));
    }
    finalizeProgressCard(card, snap, snap.status === 'failed');
    let reply = replyText(snap);
    if (snap.questions && snap.questions.length) {
      const questions = snap.questions.map((q) => q.text || q.prompt).filter(Boolean);
      if (questions.length) reply += '\n' + questions.map((question) => `• ${question}`).join('\n');
    }
    appendChat('agent', reply, snap.status === 'failed');
    state.selectedPartId = '__all__';
    state.selectedPartGroups.clear();
    if (snap.status === 'model_ready' && snap.model_url !== mainView.loadedUrl) {
      setBusy('正在加载新预览…', { showPreview: true });
    }
    await renderSnapshot(snap, { fitCamera: true });
  } catch (err) {
    if (card) finalizeProgressCard(card, null, true, err.message);
    appendChat('agent', `请求异常：${err.message}`, true);
  } finally {
    setBusy();
  }
}

async function initSession() {
  const res = await fetch('/api/session', { method: 'POST' });
  if (!res.ok) throw new Error('无法创建建模会话');
  const snap = await res.json();
  switchSession(snap);
}

async function editVersion(version) {
  if (state.busy || !state.sessionId || version === state.snapshot.version) return;
  const before = state.snapshot.version;
  setBusy(`正在打开 v${version}…`);
  try {
    const res = await fetch(`/api/session/${state.sessionId}/versions/${version}/edit`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ expected_version: before }),
    });
    const snap = await res.json();
    if (!res.ok) throw new Error(typeof snap.detail === 'string' ? snap.detail : '无法打开这个版本。');
    // Keep each version's unsubmitted edits separate until the session changes.
    if (state.parameterDrafts.size) state.versionDrafts.set(before, state.parameterDrafts);
    state.parameterDrafts = state.versionDrafts.get(version) || new Map();
    state.versionDrafts.delete(version);
    if (mainView.explodeFactor) updateExplosion(0);
    await switchSession(snap, { preserveDraft: true });
    const count = state.parameterDrafts.size;
    if (count) el('paramFeedback').textContent = `已恢复 ${count} 项待应用的修改。`;
    appendChat('agent', `已切换到 v${version}，可以继续修改。原有版本已保留。`);
  } catch (error) {
    el('statusText').textContent = error.message;
    el('paramFeedback').textContent = error.message;
  } finally {
    setBusy();
  }
}

function switchSession(snap, options) {
  state.selectedPartId = '__all__';
  state.selectedPartGroups.clear();
  state.expandedPartGroups.clear();
  el('partsList').scrollTop = el('paramScroll').scrollTop = 0;
  el('paramFeedback').textContent = '';
  return renderSnapshot(snap, options);
}

async function resumeHistorySession(history) {
  if (state.busy) throw new Error('当前模型正在处理，请稍后再打开旧会话。');
  setBusy('正在恢复会话…', { showPreview: true });
  try {
    const res = await fetch('/api/session/resume', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ run_id: history.id }),
    });
    const snap = await res.json();
    if (!res.ok) throw new Error(typeof snap.detail === 'string' ? snap.detail : '无法恢复这个会话。');
    el('chatMessages').replaceChildren();
    el('chatInput').value = '';
    for (const message of history.messages) {
      appendChat(message.role, message.text, message.error, { record: false, images: message.images });
    }
    document.querySelector('.tab-btn[data-tab="chat"]').click();
    if (snap.model_url) setBusy('正在加载历史模型…', { showPreview: true });
    await switchSession(snap);
  } finally {
    setBusy();
  }
}

// ---------------------------------------------------------------------------
// Model Settings Modal (Per-task & Persistent)
// ---------------------------------------------------------------------------
let modalDraft = null;

function buildModalDraftFromConfig(cfg) {
  const tasks = cfg?.tasks || {};
  const m = tasks.modeling || {};
  const v = tasks.vision || {};
  const c = tasks.clarify || {};
  return {
    activeTask: 'modeling',
    modeling: {
      enabled: true,
      provider: m.provider || cfg?.provider || 'mock',
      model: m.model || cfg?.model || '',
      base_url: m.base_url ?? cfg?.base_url ?? '',
      api_key: '',
      has_key: Boolean(m.has_key),
      temperature: m.temperature ?? cfg?.temperature ?? 0.2,
    },
    vision: {
      enabled: Boolean(v.enabled),
      provider: v.provider || 'gemini',
      model: v.model || 'gemini-2.5-pro',
      base_url: v.base_url ?? '',
      api_key: '',
      has_key: Boolean(v.has_key),
    },
    clarify: {
      enabled: Boolean(c.enabled),
      provider: c.provider || cfg?.provider || 'deepseek',
      model: c.model || 'deepseek-chat',
      base_url: c.base_url ?? '',
      api_key: '',
      has_key: Boolean(c.has_key),
    },
  };
}

function applyWireframeState(enabled, { persist = true } = {}) {
  state.wireframe = Boolean(enabled);
  el('wireBtn').setAttribute('aria-pressed', String(state.wireframe));
  el('wireBtn').classList.toggle('active', state.wireframe);
  for (const view of comparison.allViews()) view.applyWireframe(state.wireframe);
  if (persist) persistUiPreferences({ wireframe: state.wireframe });
}

function saveCurrentTaskFormIntoDraft() {
  if (!modalDraft) return;
  const t = modalDraft.activeTask;
  if (t === 'appearance') return;
  const d = modalDraft[t];
  if (t !== 'modeling') d.enabled = el('taskOverrideToggle').checked;
  d.provider = el('providerSelect').value;
  d.model = el('modelInput').value.trim() || el('modelSelect').value;
  d.base_url = el('baseUrlInput').value;
  const typedKey = el('apiKeyInput').value.trim();
  if (typedKey) d.api_key = typedKey;
  if (t === 'modeling') d.temperature = parseFloat(el('tempInput').value);
}

function renderTaskTabs() {
  if (!modalDraft) return;
  document.querySelectorAll('#configTaskTabs [data-task-tab]').forEach((btn) => {
    const active = btn.dataset.taskTab === modalDraft.activeTask;
    btn.classList.toggle('active', active);
    btn.setAttribute('aria-selected', String(active));
  });
}

async function refreshRunsStats() {
  const txt = el('runsStatsText');
  if (!txt) return;
  txt.textContent = '正在统计磁盘占用…';
  try {
    const res = await fetch('/api/runs/stats', { cache: 'no-store' });
    if (!res.ok) throw new Error('stats failed');
    const s = await res.json();
    txt.textContent = `共 ${s.run_count} 个会话 · ${s.total_mb} MB（可清理 ${s.reclaimable_mb} MB，含 ${s.empty_dir_count} 个空目录、${s.cache_dir_count} 个缓存）`;
  } catch {
    txt.textContent = '无法获取 runs/ 磁盘统计。';
  }
}

function loadTaskDraftIntoForm(taskKey) {
  if (!modalDraft) return;
  modalDraft.activeTask = taskKey;
  renderTaskTabs();
  const isAppearance = taskKey === 'appearance';
  el('apiConfigSection').hidden = isAppearance;
  el('appearanceSection').hidden = !isAppearance;
  el('testModelBtn').hidden = isAppearance;
  if (isAppearance) {
    const prefs = themeController.getPreferences();
    el('prefThemeSelect').value = prefs.theme;
    el('prefGridSelect').value = prefs.grid;
    el('prefWireframeCheck').checked = Boolean(state.wireframe);
    el('modelTestMsg').textContent = '界面设置会自动保存到本地配置文件。';
    void refreshRunsStats();
    return;
  }
  const d = modalDraft[taskKey];
  const isTaskOverride = taskKey !== 'modeling';
  el('taskOverrideRow').hidden = !isTaskOverride;
  el('taskOverrideToggle').checked = Boolean(d.enabled);
  el('providerSelect').value = d.provider;
  syncProviderFields(d.provider, {
    model: d.model,
    base_url: d.base_url,
    api_key: d.api_key,
    has_key: d.has_key,
    temperature: modalDraft.modeling.temperature,
  });
  updateTaskOverrideDisabledState();
}

function updateTaskOverrideDisabledState() {
  if (!modalDraft) return;
  if (modalDraft.activeTask === 'appearance') return;
  const disabled = modalDraft.activeTask !== 'modeling' && !el('taskOverrideToggle').checked;
  for (const id of ['providerSelect', 'modelSelect', 'modelInput', 'apiKeyInput', 'baseUrlInput']) {
    el(id).disabled = disabled;
  }
}

async function loadConfig() {
  const res = await fetch('/api/config');
  state.config = await res.json();
  const sel = el('providerSelect');
  sel.replaceChildren(...state.config.providers.map((p) => new Option(p.label, p.key)));
  modalDraft = buildModalDraftFromConfig(state.config);
  loadTaskDraftIntoForm('modeling');
  renderModelPill(state.config);
  if (state.config.ui) {
    themeController.applyPreferences(state.config.ui, { persistLocal: true });
    if (typeof state.config.ui.wireframe === 'boolean') {
      applyWireframeState(state.config.ui.wireframe, { persist: false });
    }
  }
}

function renderModelPill(config) {
  const pill = el('modelBtn');
  if (config.using_mock) {
    pill.className = 'pill btn-pill mock';
    pill.textContent = '● Mock（离线）';
  } else {
    pill.className = 'pill btn-pill live';
    const visBadge = config.vision_enabled ? ' + 视觉' : '';
    pill.textContent = `● ${config.label} · ${config.model}${visBadge}`;
  }
}

function syncProviderFields(providerKey, initial = null) {
  const p = (state.config?.providers || []).find((x) => x.key === providerKey);
  if (!p) return;
  const model = initial ? (initial.model || p.saved_model || p.default_model) : (p.saved_model || p.default_model);
  const modelSelect = el('modelSelect');
  const usesPreset = p.models.includes(model);
  modelSelect.replaceChildren(
    ...p.models.map((id) => new Option(id, id)),
    new Option('自定义模型 ID（下方输入）', ''),
  );
  modelSelect.value = usesPreset ? model : '';
  el('modelPresetField').hidden = !p.models.length;
  el('customModelField').hidden = false;
  el('modelInput').value = model || '';
  el('baseUrlInput').value = initial && initial.base_url !== undefined && initial.base_url !== ''
    ? initial.base_url
    : (p.saved_base_url || p.base_url);
  el('apiKeyInput').value = initial?.api_key || '';
  const hasSaved = Boolean(p.has_env_key || initial?.has_key);
  const keySettings = [p.api_key_env, p.api_key_fallback_env].filter(Boolean).join(' / ');
  el('apiKeyInput').placeholder = hasSaved
    ? '已有已保存密钥，留空沿用'
    : (keySettings ? `填写密钥，或设置 ${keySettings}` : '可留空');
  const tempVal = initial?.temperature ?? state.config.temperature ?? 0.2;
  el('tempInput').value = tempVal;
  el('tempVal').textContent = String(tempVal);
  el('apiKeyInput').closest('.field').hidden = Boolean(p.codex_cli && !p.needs_key);
  el('baseUrlInput').closest('.field').hidden = Boolean(p.codex_cli);
  el('tempInput').closest('.field').hidden = Boolean(p.codex_cli) || (modalDraft && modalDraft.activeTask !== 'modeling');
  el('modelTestMsg').textContent = p.note || '可点击测试连接或应用并保存。';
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
setupPaneLayout();

const { update: updateDownloads, renderCards: renderExportCards } = setupExports(state);

document.querySelectorAll('.tab-btn').forEach((btn) => {
  btn.onclick = () => {
    document.querySelectorAll('.tab-btn').forEach((b) => b.classList.remove('active'));
    document.querySelectorAll('.tab-body').forEach((b) => b.classList.remove('active'));
    btn.classList.add('active');
    el('tab-' + btn.dataset.tab).classList.add('active');
    if (state.busy && btn.dataset.tab === 'trace') {
      const trace = el('traceList');
      trace.scrollTop = trace.scrollHeight;
    }
  };
});

el('sendBtn').onclick = () => sendChat(el('chatInput').value);
el('attachImageBtn')?.addEventListener('click', () => el('chatImageInput')?.click());
el('chatImageInput')?.addEventListener('change', async (e) => {
  await addPendingImages(e.target.files);
  e.target.value = '';
});
el('chatInput').addEventListener('paste', async (e) => {
  const files = Array.from(e.clipboardData?.items || [])
    .filter((item) => item.kind === 'file' && item.type.startsWith('image/'))
    .map((item) => item.getAsFile())
    .filter(Boolean);
  if (files.length) await addPendingImages(files);
});
const chatInputBox = el('chatInput').closest('.chat-input-row');
chatInputBox?.addEventListener('dragover', (e) => { e.preventDefault(); });
chatInputBox?.addEventListener('drop', async (e) => {
  if (e.dataTransfer?.files?.length) {
    e.preventDefault();
    await addPendingImages(e.dataTransfer.files);
  }
});
el('chatInput').addEventListener('keydown', (e) => {
  if (e.key === 'Enter' && !e.shiftKey && !e.isComposing && e.keyCode !== 229) {
    e.preventDefault();
    sendChat(el('chatInput').value);
  }
});

document.querySelectorAll('[data-recovery]').forEach((btn) => {
  btn.onclick = () => sendChat(btn.dataset.recovery);
});

el('newSessionBtn').onclick = async () => {
  if (state.busy) return;
  setBusy('正在创建会话…');
  try {
    await initSession();
    el('chatMessages').replaceChildren();
    el('chatInput').value = '';
    appendChat('agent', '已开启新会话。请描述你想创建的零件或装配体需求。', false, { record: false });
    el('chatInput').focus();
  } catch (err) {
    appendChat('agent', err.message, true, { record: false });
  } finally {
    setBusy();
  }
};

el('resetParamsBtn').onclick = () => {
  state.parameterDrafts.clear();
  el('paramFeedback').textContent = '已撤销未应用的修改。';
  renderParamSliders();
};

el('applyParamsBtn').onclick = applyParameterDrafts;

document.querySelectorAll('[data-view]').forEach((btn) => {
  btn.onclick = () => {
    for (const view of comparison.views()) view.setView(btn.dataset.view);
  };
});

el('wireBtn').onclick = () => {
  applyWireframeState(!state.wireframe, { persist: true });
};

const directionButtons = [...document.querySelectorAll('[data-explode]')];
const intensity = el('explodeRange');
let lastIntensity = 75;

function showExplosionControls() {
  refreshClip();
  const views = comparison.views();
  if (views[0].loadedUrl) markPreset(views[0].camera);
  const available = views.some(view => view.partMeshes.length > 1 || view.overlayParts.length > 1);
  const percent = available ? views[0].explodeFactor : 0;
  for (const button of directionButtons) {
    button.disabled = !available;
    button.setAttribute('aria-pressed', String(percent > 0 && button.dataset.explode === views[0].explodeMode));
  }
  el('collapseAssembly').disabled = !percent;
  intensity.disabled = !available;
  intensity.value = percent;
  intensity.style.setProperty('--fill', percent + '%');
  el('explodeValue').textContent = percent + '%';
}

function updateExplosion(percent, mode = comparison.views()[0].explodeMode) {
  if (percent) {
    lastIntensity = percent;
    if (state.measureMode) {
      el('measureBtn').click();
    }
  }
  const views = comparison.views();
  for (const view of views) {
    view.explodeMode = mode;
    view.applyExplode(percent);
  }
  for (const view of views) {
    // Looking straight down the expansion axis hides the separation.
    const direction = view.camera.getWorldDirection(new THREE.Vector3());
    const endOn = mode === 'vertical' && Math.abs(direction.z) > 0.98 ||
                  mode === 'horizontal' && Math.abs(direction.x) > 0.98;
    view.setView(percent && endOn ? 'iso' : 'fit');
  }
  showExplosionControls();
}

for (const button of directionButtons) {
  button.onclick = () => updateExplosion(Number(intensity.value) || lastIntensity, button.dataset.explode);
}
intensity.oninput = () => updateExplosion(Number(intensity.value));
el('collapseAssembly').onclick = () => updateExplosion(0);

// ---- Mechanism Motion Simulation Controls ----
const motionState = { key: null, unit: '', baking: false };

function showMotionControls(snap) {
  const sel = el('motionParam');
  const startIn = el('motionStart');
  const endIn = el('motionEnd');
  const playBtn = el('motionPlayBtn');
  const scrub = el('motionScrub');
  const speedSel = el('motionSpeed');
  const resetBtn = el('motionResetBtn');
  const valOut = el('motionValue');
  const cands = (snap && snap.status === 'model_ready' && snap.motion_candidates) ? snap.motion_candidates : [];
  const hasModel = Boolean(snap && snap.model_url && cands.length);
  const bar = el('motionBar');
  if (bar) bar.hidden = !hasModel;
  if (!hasModel) {
    sel.innerHTML = '';
    sel.disabled = startIn.disabled = endIn.disabled = playBtn.disabled = scrub.disabled = speedSel.disabled = resetBtn.disabled = true;
    playBtn.textContent = '播放';
    valOut.textContent = '—';
    motionState.key = null;
    return;
  }
  const prevParam = sel.value;
  sel.innerHTML = cands.map(c => `<option value="${escapeHtml(c.param)}">${escapeHtml(c.param)}${c.unit ? ' (' + escapeHtml(c.unit) + ')' : ''}</option>`).join('');
  const chosen = cands.find(c => c.param === prevParam) || cands[0];
  sel.value = chosen.param;
  if (prevParam !== chosen.param || !startIn.value) {
    startIn.value = String(chosen.default_start);
    endIn.value = String(chosen.default_end);
  }
  motionState.unit = chosen.unit || '';
  sel.disabled = startIn.disabled = endIn.disabled = playBtn.disabled = speedSel.disabled = false;
  scrub.disabled = !mainView.motion.seq;
  resetBtn.disabled = !mainView.motion.seq && !mainView.motion.playing;
  playBtn.textContent = mainView.motion.playing ? '暂停' : '播放';
  if (!mainView.motion.seq) valOut.textContent = `${chosen.current}${motionState.unit}`;
}

el('motionParam').onchange = () => {
  const cands = state.snapshot?.motion_candidates || [];
  const chosen = cands.find(c => c.param === el('motionParam').value);
  if (chosen) {
    el('motionStart').value = String(chosen.default_start);
    el('motionEnd').value = String(chosen.default_end);
    motionState.unit = chosen.unit || '';
    el('motionValue').textContent = `${chosen.current}${motionState.unit}`;
  }
  mainView.clearMotion();
  motionState.key = null;
  el('motionPlayBtn').textContent = '播放';
  el('motionScrub').value = '0';
  el('motionScrub').disabled = true;
  el('motionResetBtn').disabled = true;
};

function _motionCacheKey() {
  const ver = state.snapshot?.version || 0;
  return `${state.sessionId}:v${ver}:${el('motionParam').value}:${el('motionStart').value}:${el('motionEnd').value}`;
}

function _onMotionTick(progress, val) {
  el('motionScrub').value = String(Math.round(progress * 1000));
  if (val != null) el('motionValue').textContent = `${Number(val).toFixed(1)}${motionState.unit}`;
}

el('motionPlayBtn').onclick = async () => {
  if (motionState.baking || !state.sessionId) return;
  const playBtn = el('motionPlayBtn');
  if (mainView.motion.playing) {
    mainView.motion.playing = false;
    playBtn.textContent = '播放';
    return;
  }
  const key = _motionCacheKey();
  if (mainView.motion.seq && motionState.key === key) {
    if (mainView.explodeFactor) updateExplosion(0);
    mainView.motion.speed = Number(el('motionSpeed').value) || 1;
    mainView.motion.lastTs = performance.now();
    mainView.motion.playing = true;
    playBtn.textContent = '暂停';
    el('motionResetBtn').disabled = false;
    return;
  }
  motionState.baking = true;
  playBtn.disabled = true;
  playBtn.textContent = '计算运动…';
  try {
    if (mainView.explodeFactor) updateExplosion(0);
    const res = await fetch(`/api/session/${state.sessionId}/motion/bake`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        param: el('motionParam').value,
        start: Number(el('motionStart').value),
        end: Number(el('motionEnd').value),
        steps: 72,
      }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || '运动求解失败');
    await mainView.setMotionSequence(data, _onMotionTick);
    motionState.key = key;
    mainView.motion.speed = Number(el('motionSpeed').value) || 1;
    mainView.motion.lastTs = performance.now();
    mainView.motion.playing = true;
    el('motionScrub').disabled = false;
    el('motionResetBtn').disabled = false;
    playBtn.textContent = '暂停';
  } catch (err) {
    console.error('[motion/bake]', err);
    el('statusText').textContent = err.message || '运动求解失败';
    playBtn.textContent = '播放';
  } finally {
    motionState.baking = false;
    playBtn.disabled = false;
  }
};

el('motionScrub').oninput = () => {
  if (!mainView.motion.seq) return;
  mainView.motion.playing = false;
  el('motionPlayBtn').textContent = '播放';
  const seq = mainView.motion.seq;
  const p = Number(el('motionScrub').value) / 1000;
  const q = Number(seq.start) + (Number(seq.end) - Number(seq.start)) * p;
  mainView.applyMotionAtValue(q, p);
  el('motionValue').textContent = `${Number(q).toFixed(1)}${motionState.unit}`;
};

el('motionSpeed').onchange = () => {
  mainView.motion.speed = Number(el('motionSpeed').value) || 1;
};

el('motionResetBtn').onclick = () => {
  mainView.clearMotion();
  motionState.key = null;
  el('motionPlayBtn').textContent = '播放';
  el('motionScrub').value = '0';
  el('motionScrub').disabled = true;
  el('motionResetBtn').disabled = true;
  const cands = state.snapshot?.motion_candidates || [];
  const chosen = cands.find(c => c.param === el('motionParam').value);
  el('motionValue').textContent = chosen ? `${chosen.current}${motionState.unit}` : '—';
};

el('showGrid').onchange = () => {
  for (const view of comparison.allViews()) view.grid.visible = el('showGrid').checked;
};

const refreshClip = setupClipTools(comparison, setFill);

// 3D Measurement (click 2 surface points -> distance + insert into chat)
el('measureBtn').onclick = () => {
  if (!state.measureMode && mainView.explodeFactor) {
    updateExplosion(0);
    el('measureText').textContent = '已合拢，点击模型表面两个点进行测距';
  }
  state.measureMode = !state.measureMode;
  el('measureBtn').setAttribute('aria-pressed', String(state.measureMode));
  el('measureBtn').classList.toggle('active', state.measureMode);
  el('measureBanner').classList.toggle('visible', state.measureMode);
  if (!state.measureMode) el('clearMeasureBtn').click();
};

// Only the editable viewport owns the inspector. Historical A/B views and
// incremental previews must never select a row in the current model.
bindSurfaceTap(mainView.renderer.domElement, e => {
  if (state.busy || mainView.container.hidden || !mainView.loadedUrl ||
      mainView.loadedUrl !== state.snapshot?.model_url) return;
  const hit = pickSurface(mainView, e.clientX, e.clientY);
  if (!state.measureMode) {
    if (!hit) {
      if (!el('clearSelection').hidden) el('clearSelection').click();
      return;
    }
    // A plain STL has no node IDs. Only resolve it when there is a single
    // unambiguous independent component in the current snapshot.
    if (hit.partId === '__all__') {
      const solids = (state.snapshot.parts || []).filter(part => part.kind === '独立部件');
      if (solids.length === 1) hit.partId = solids[0].id;
    }
    revealPickedPart(el('partsList'), hit.partId);
    return;
  }
  if (!hit) return;
  const pt = hit.point;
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

el('clearSelection').onclick = () => {
  state.selectedPartGroups.clear();
  state.selectedPartId = '__all__';
  el('partsList').scrollTop = el('paramScroll').scrollTop = 0;
  syncPartSelection();
  renderParamSliders();
};

el('citePartBtn').onclick = () => {
  const ids = selectedPartIds();
  if (!ids.size) return;
  const label = state.selectedPartGroups.size
    ? [...state.selectedPartGroups].map((key) => {
      const group = state.partGroups.get(key);
      return `${group.label}（${group.parts.map((p) => p.id).join(', ')}）`;
    }).join('、')
    : (state.snapshot?.parts || []).filter((p) => ids.has(p.id)).map((p) => `${p.name} (${p.id})`).join('、');
  el('chatInput').value = `[选中部件: ${label}] ` + el('chatInput').value;
  el('chatInput').focus();
};

// Modal handlers
function closeModelModal() {
  el('apiKeyInput').value = '';
  el('modelModal').classList.remove('open');
  el('modelBtn').focus();
}

function openSettingsModal(initialTab = 'modeling') {
  if (!state.config) return;
  modalDraft = buildModalDraftFromConfig(state.config);
  loadTaskDraftIntoForm(initialTab);
  el('modelModal').classList.add('open');
  if (initialTab === 'appearance') el('prefThemeSelect').focus();
  else el('providerSelect').focus();
}

el('modelBtn').onclick = () => openSettingsModal('modeling');
el('settingsBtn').onclick = () => openSettingsModal('appearance');
el('prefThemeSelect').onchange = () => {
  themeController.applyPreferences({ theme: el('prefThemeSelect').value }, { persistLocal: true });
  persistUiPreferences({ theme: el('prefThemeSelect').value });
};
el('prefGridSelect').onchange = () => {
  themeController.applyPreferences({ grid: el('prefGridSelect').value }, { persistLocal: true });
  persistUiPreferences({ grid: el('prefGridSelect').value });
};
el('prefWireframeCheck').onchange = () => {
  applyWireframeState(el('prefWireframeCheck').checked, { persist: true });
};
el('createShortcutBtn').onclick = async () => {
  const btn = el('createShortcutBtn');
  btn.disabled = true;
  el('modelTestMsg').textContent = '正在创建桌面快捷方式…';
  try {
    const res = await fetch('/api/ui/desktop-shortcut', { method: 'POST' });
    const data = await res.json();
    el('modelTestMsg').textContent = (data.ok ? '✅ ' : '❌ ') + (data.message || '操作完成');
  } catch {
    el('modelTestMsg').textContent = '创建快捷方式失败。';
  } finally {
    btn.disabled = false;
  }
};
el('cleanupRunsBtn').onclick = async () => {
  const btn = el('cleanupRunsBtn');
  btn.disabled = true;
  el('modelTestMsg').textContent = '正在清理空目录与中间缓存…';
  try {
    const res = await fetch('/api/runs/cleanup', { method: 'POST' });
    const data = await res.json();
    el('modelTestMsg').textContent = `✅ 已释放 ${data.freed_mb ?? 0} MB（删除 ${data.removed_empty_dirs ?? 0} 个空目录、${data.removed_cache_dirs ?? 0} 个缓存目录）`;
    await refreshRunsStats();
  } catch {
    el('modelTestMsg').textContent = '清理失败，本地服务未返回结果。';
  } finally {
    btn.disabled = false;
  }
};
el('closeModalBtn').onclick = closeModelModal;
el('cancelModelBtn').onclick = closeModelModal;
document.querySelectorAll('#configTaskTabs [data-task-tab]').forEach((btn) => {
  btn.onclick = () => {
    saveCurrentTaskFormIntoDraft();
    loadTaskDraftIntoForm(btn.dataset.taskTab);
  };
});
el('taskOverrideToggle').onchange = () => {
  saveCurrentTaskFormIntoDraft();
  updateTaskOverrideDisabledState();
};
el('providerSelect').onchange = (e) => {
  syncProviderFields(e.target.value, null);
  saveCurrentTaskFormIntoDraft();
};
el('modelSelect').onchange = () => {
  const picked = el('modelSelect').value;
  if (picked) el('modelInput').value = picked;
  else el('modelInput').focus();
  saveCurrentTaskFormIntoDraft();
};
el('modelInput').oninput = () => {
  const val = el('modelInput').value.trim();
  const hasOption = [...el('modelSelect').options].some((opt) => opt.value === val);
  el('modelSelect').value = hasOption ? val : '';
  saveCurrentTaskFormIntoDraft();
};
el('tempInput').oninput = (e) => {
  el('tempVal').textContent = e.target.value;
  saveCurrentTaskFormIntoDraft();
};

const gatherTaskTestReq = () => {
  saveCurrentTaskFormIntoDraft();
  const t = modalDraft?.activeTask || 'modeling';
  const d = modalDraft?.[t] || {};
  return {
    provider: d.provider || el('providerSelect').value,
    model: d.model || el('modelInput').value.trim(),
    api_key: d.api_key || el('apiKeyInput').value || null,
    base_url: d.base_url ?? el('baseUrlInput').value,
    temperature: parseFloat(el('tempInput').value),
    session_id: state.sessionId,
    task: t,
  };
};

const gatherApplyReq = () => {
  saveCurrentTaskFormIntoDraft();
  const m = modalDraft.modeling;
  const v = modalDraft.vision;
  const c = modalDraft.clarify;
  return {
    provider: m.provider,
    model: m.model,
    api_key: m.api_key || null,
    base_url: m.base_url,
    temperature: m.temperature,
    session_id: state.sessionId,
    vision: {
      enabled: Boolean(v.enabled),
      provider: v.provider,
      model: v.model,
      api_key: v.api_key || null,
      base_url: v.base_url,
    },
    clarify: {
      enabled: Boolean(c.enabled),
      provider: c.provider,
      model: c.model,
      api_key: c.api_key || null,
      base_url: c.base_url,
    },
    ui: {
      theme: el('prefThemeSelect').value,
      grid: el('prefGridSelect').value,
      wireframe: el('prefWireframeCheck').checked,
    },
  };
};

el('testModelBtn').onclick = async () => {
  el('testModelBtn').disabled = true;
  el('modelTestMsg').textContent = '正在测试连接…';
  const request = gatherTaskTestReq();
  try {
    const res = await fetch('/api/model/test', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(request),
    });
    const data = await res.json();
    el('modelTestMsg').textContent = (data.ok ? '✅ ' : '❌ ') + (data.message || '连接测试失败');
  } catch {
    el('modelTestMsg').textContent = '连接测试失败，本地工作台未返回结果。';
  } finally {
    el('testModelBtn').disabled = false;
  }
};

el('applyModelBtn').onclick = async () => {
  el('applyModelBtn').disabled = true;
  try {
    const res = await fetch('/api/model/apply', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(gatherApplyReq()),
    });
    const config = await res.json();
    if (!res.ok) {
      el('modelTestMsg').textContent = typeof config.detail === 'string' ? config.detail : '模型配置无效。';
      return;
    }
    state.config = config;
    modalDraft = buildModalDraftFromConfig(config);
    renderModelPill(config);
    closeModelModal();
  } catch {
    el('modelTestMsg').textContent = '无法应用模型，本地工作台未返回结果。';
  } finally {
    el('applyModelBtn').disabled = state.busy;
  }
};

setBusy('正在连接本地服务…');
try {
  await loadConfig();
  await initSession();
} catch (err) {
  appendChat('agent', `无法启动建模会话：${err.message}`, true, { record: false });
} finally {
  setBusy();
}
