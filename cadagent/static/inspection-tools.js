import { Box3, Vector2 } from './vendor/three/three.module.min.js';

// GLTFLoader sanitizes node.name for animation bindings. The original part ID
// (including dots, spaces and brackets) is preserved separately.
export function meshPartId(mesh) {
  return mesh.userData.name || mesh.parent?.userData.name || mesh.name || mesh.parent?.name || '__all__';
}

// OrbitControls captures the pointer. Reject a drag even if it ends where it
// started, and cancel the entire gesture when a second finger joins it.
export function bindSurfaceTap(canvas, tap) {
  let start;
  const moved = event => Math.hypot(event.clientX - start.x, event.clientY - start.y) > 4;
  canvas.addEventListener('pointerdown', event => {
    start = event.isPrimary && event.button === 0 && !event.ctrlKey && !event.shiftKey && !event.metaKey
      ? { id: event.pointerId, x: event.clientX, y: event.clientY } : null;
  });
  canvas.addEventListener('pointermove', event => {
    if (start?.id === event.pointerId && moved(event)) start = null;
  });
  canvas.addEventListener('pointercancel', () => { start = null; });
  canvas.addEventListener('pointerup', event => {
    if (start?.id !== event.pointerId) return;
    const click = !moved(event);
    start = null;
    if (click) tap(event);
  });
}

export function pickSurface(view, clientX, clientY) {
  const rect = view.renderer.domElement.getBoundingClientRect();
  if (!rect.width || !rect.height) return null;
  const ndc = new Vector2(
    ((clientX - rect.left) / rect.width) * 2 - 1,
    -((clientY - rect.top) / rect.height) * 2 + 1
  );
  const meshes = [];
  // A mesh animation hides the original model. Only raycast the displayed
  // frame, excluding the grid, edge helpers, clip guide and measurement dots.
  const root = view.modelRoot.visible ? view.modelRoot : view.motion.meshFrames[view.motion.activeMeshIdx];
  if (!root) return null;
  root.updateMatrixWorld(true);
  root.traverseVisible(node => {
    if (node.isMesh && node.material.visible) meshes.push(node);
  });
  view.camera.updateMatrixWorld();
  view.raycaster.setFromCamera(ndc, view.camera);
  const hit = view.raycaster.intersectObjects(meshes, false)
    .find(({ point }) => !view.clip.enabled || view.clipPlane.distanceToPoint(point) >= -1e-6);
  return hit ? { point: hit.point, partId: meshPartId(hit.object) } : null;
}

export function revealPickedPart(list, partId) {
  const row = Array.from(list.querySelectorAll('[data-part-id]')).find(r => r.dataset.partId === partId);
  if (!row) return;
  const members = row.closest('.part-group-members');
  const header = members?.previousElementSibling;
  if (members?.hidden) header.querySelector('.part-group-expand').click();
  row.click(); // Reuse list selection, including grouped parameter filtering.
  // Scroll only the parts list. Scrolling its ancestors would hide the model
  // on narrow screens where the inspector stacks below the viewport.
  const bounds = list.getBoundingClientRect();
  const target = row.getBoundingClientRect();
  const top = bounds.top + (header?.offsetHeight || 0);
  if (target.top < top) list.scrollTop += target.top - top;
  else if (target.bottom > bounds.bottom) list.scrollTop += target.bottom - bounds.bottom;
}

// The common [-100, 100] slider represents a fraction of each version's
// bounds. Resolve thin parts in both versions even if an explosion widens
// the full assembly. A decimal step keeps the centre and both ends reachable.
export function clipScale(views, axis) {
  const extents = [];
  const box = new Box3();
  let limit = 1;
  for (const view of views) {
    const bounds = view.displayBounds();
    const min = bounds.min[axis], span = bounds.max[axis] - min;
    if (!Number.isFinite(span) || span <= 0) continue;
    extents.push({ min, span });
    let thickness = span;
    for (const { mesh } of [...view.partMeshes, ...view.overlayParts]) {
      box.setFromObject(mesh);
      const size = box.max[axis] - box.min[axis];
      if (size > 0) thickness = Math.min(thickness, size);
    }
    // At least ten steps across the thinnest part. Keep a half-millimetre
    // upper bound on large workpieces, with a finite resolution for outliers.
    limit = Math.min(limit, 200 * Math.min(0.5, thickness / 10) / span);
  }
  const step = [1, .5, .2, .1, .05, .02, .01, .005, .002, .001].find(s => s <= limit) ?? .0001;
  return { extents, step };
}

export function describeClip({ extents, step }, axis, ratio) {
  if (!extents.length) return '';
  const fraction = (ratio + 100) / 200;
  if (extents.length > 1) {
    return `A / B ${Number((fraction * 100).toFixed(5))}% · 步长 ${step / 2}%`;
  }
  const { min, span } = extents[0];
  const stepMm = span * step / 200;
  // Round away mesh noise near zero without losing the increment on models
  // whose origin is far from the cut.
  const digits = Math.max(0, Math.min(8, 2 - Math.floor(Math.log10(stepMm))));
  const mm = n => Number(n.toFixed(digits)) + ' mm';
  return `${axis.toUpperCase()} ${mm(min + span * fraction)} · 步长 ${mm(stepMm)}`;
}

export function setupClipTools(comparison, setFill) {
  const on = document.getElementById('clipEnable');
  const axis = document.getElementById('clipAxis');
  const range = document.getElementById('clipRange');
  const flip = document.getElementById('clipFlipBtn');
  const readout = document.createElement('div');
  readout.className = 'clip-readout';
  readout.hidden = true;
  const position = document.createElement('span');
  const cap = document.createElement('span');
  cap.id = 'clipCapHint';
  cap.textContent = '剖面未封盖';
  cap.title = '剖切只改变预览，不生成实体端盖，也不影响模型导出。';
  readout.append(position, cap);
  range.closest('.clipping').after(readout);
  range.setAttribute('aria-describedby', cap.id);
  let scale;

  function update() {
    const ratio = Number(range.value);
    const description = on.checked ? describeClip(scale, axis.value, ratio) : '';
    readout.hidden = !on.checked;
    position.textContent = description || '暂无可剖切的模型';
    cap.hidden = !description;
    if (description) range.setAttribute('aria-valuetext', description);
    else range.removeAttribute('aria-valuetext');
    range.title = description ? description + '。方向键微调。' : '';
    setFill(range);
    const flipped = flip.getAttribute('aria-pressed') === 'true';
    for (const view of comparison.allViews()) {
      view.setClip({ enabled: on.checked, axis: axis.value, ratio, flipped });
    }
  }

  function refresh() {
    axis.disabled = range.disabled = flip.disabled = !on.checked;
    if (on.checked) {
      scale = clipScale(comparison.views(), axis.value);
      range.step = String(scale.step);
      range.value = String(Math.round(Number(range.value) / scale.step) * scale.step);
    }
    update();
  }

  on.onchange = axis.onchange = refresh;
  range.oninput = update;
  flip.onclick = () => {
    const flipped = flip.getAttribute('aria-pressed') !== 'true';
    flip.setAttribute('aria-pressed', String(flipped));
    flip.classList.toggle('active', flipped);
    update();
  };
  return () => { if (on.checked) refresh(); };
}
