import assert from 'node:assert/strict';
import test from 'node:test';
import {
  Box3, BoxGeometry, Group, Mesh, OrthographicCamera, Plane, Raycaster, Vector3,
} from '../cadagent/static/vendor/three/three.module.min.js';
import {
  bindSurfaceTap, clipScale, describeClip, pickSurface, revealPickedPart,
} from '../cadagent/static/inspection-tools.js';

function model(...meshes) {
  const modelRoot = new Group();
  meshes.forEach(mesh => modelRoot.add(mesh));
  const camera = new OrthographicCamera(-5, 5, 5, -5, .1, 20);
  camera.position.z = 10;
  return {
    modelRoot, camera, raycaster: new Raycaster(), clip: { enabled: false },
    renderer: { domElement: { getBoundingClientRect: () => ({ left: 20, top: 30, width: 100, height: 100 }) } },
    partMeshes: meshes.map(mesh => ({ mesh })), overlayParts: [],
    displayBounds: () => new Box3().setFromObject(modelRoot),
  };
}

test('picking and measuring use the same visible surface and preserve GLB node IDs', () => {
  const front = new Mesh(new BoxGeometry(3, 3, 1));
  front.position.z = 3;
  front.name = 'keycap2_Shift';
  front.userData.name = 'keycap.2 [Shift]';
  const back = new Mesh(new BoxGeometry(4, 4, 1));
  back.name = 'switch';
  const view = model(back, front);
  assert.equal(pickSurface(view, 70, 80).partId, 'keycap.2 [Shift]');
  assert.equal(pickSurface(view, 70, 80).point.z, 3.5);
  assert.equal(pickSurface(view, 21, 31), null);
  view.clip.enabled = true;
  view.clipPlane = new Plane(new Vector3(0, 0, -1), 1);
  const hit = pickSurface(view, 70, 80);
  assert.equal(hit.partId, 'switch');
  assert.equal(hit.point.z, .5);
  view.clipPlane.negate();
  assert.equal(pickSurface(view, 70, 80).partId, 'keycap.2 [Shift]');
  front.position.x = 5;
  assert.equal(pickSurface(view, 70, 80), null);
});

test('mesh playback ignores hidden parts of the resting model', () => {
  const view = model(new Mesh(new BoxGeometry(8, 8, 2)));
  view.modelRoot.visible = false;
  const frame = new Mesh(new BoxGeometry(1, 1, 1));
  frame.name = 'arm';
  view.motion = { meshFrames: [frame], activeMeshIdx: 0 };
  assert.equal(pickSurface(view, 70, 80).partId, 'arm');
  assert.equal(pickSurface(view, 90, 80), null);
});

test('orbit drag, secondary buttons, pinch and cancelled gestures do not select or measure', () => {
  const canvas = new EventTarget();
  let taps = 0;
  bindSurfaceTap(canvas, () => taps++);
  const send = (type, extra) => canvas.dispatchEvent(Object.assign(new Event('pointer' + type), {
    clientX: 30, clientY: 40, button: 0, pointerId: 1, isPrimary: true, ...extra,
  }));
  send('down'); send('move', { clientX: 36 }); send('up');
  send('down'); send('up', { clientY: 65 });
  send('down', { button: 2 }); send('up');
  send('down'); send('down', { pointerId: 2, isPrimary: false }); send('up');
  send('down'); send('cancel'); send('up');
  assert.equal(taps, 0);
  send('down'); send('up', { clientX: 31 });
  assert.equal(taps, 1);
});

test('an inspector row is expanded, selected and scrolled out from under the sticky header', () => {
  const members = { hidden: true, previousElementSibling: {
    offsetHeight: 40,
    querySelector: () => ({ click: () => { members.hidden = false; } }),
  } };
  const row = {
    dataset: { partId: 'keycap.2 [Shift]' },
    closest: () => members,
    click() { assert.equal(members.hidden, false); this.selected = true; },
    getBoundingClientRect: () => ({ top: 90, bottom: 130 }),
  };
  const list = {
    scrollTop: 150, querySelectorAll: () => [row],
    getBoundingClientRect: () => ({ top: 70, bottom: 300 }),
  };
  revealPickedPart(list, 'missing');
  assert.equal(members.hidden, true);
  revealPickedPart(list, row.dataset.partId);
  assert.equal(row.selected, true);
  assert.equal(list.scrollTop, 130);
});

test('clip increments resolve thin layers and adapt to axis, explosion and version changes', () => {
  const plate = new Mesh(new BoxGeometry(30, 20, .5));
  const base = new Mesh(new BoxGeometry(30, 20, 10));
  plate.position.z = 14.75;
  const view = model(plate, base);
  const z = clipScale([view], 'z');
  assert.equal(z.step, .5);
  assert.equal(describeClip(z, 'z', 0), 'Z 5 mm · 步长 0.05 mm');
  assert.equal(clipScale([view], 'x').step, 1);
  plate.position.z += 100;
  const exploded = clipScale([view], 'z');
  assert.ok(exploded.step < z.step);
  const sideBySide = clipScale([model(new Mesh(new BoxGeometry(50, 15, 12))), view], 'z');
  assert.equal(sideBySide.step, exploded.step);
  assert.equal(describeClip(sideBySide, 'z', -100), 'A / B 0% · 步长 0.025%');
  assert.equal(describeClip(clipScale([model()], 'z'), 'z', 0), '');
});
