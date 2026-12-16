import assert from 'node:assert/strict';
import test from 'node:test';
import { Box3, BoxGeometry, Group, Mesh, Vector3 } from '../cadagent/static/vendor/three/three.module.min.js';
import { prepareExplosion, positionExplosion } from '../cadagent/static/exploded-view.js';

function fixture(rows, rotate = false) {
  const root = new Group();
  if (rotate) {
    root.rotation.y = Math.PI / 2;
    root.scale.set(2, 1, 0.5);
  }
  const parts = rows.map(([x, y, z, w = 3]) => {
    const mesh = new Mesh(new BoxGeometry(w, 2, 1));
    mesh.position.set(x, y, z);
    root.add(mesh);
    return { mesh };
  });
  const bounds = new Box3().setFromObject(root);
  prepareExplosion(parts, bounds);
  return parts;
}

test('vertical mode opens a stack, keeping co-planar rows together even with GLB rounding', () => {
  const parts = fixture([[0,0,0,60],[0,0,1,59],[-10,0,2],[10,0,2.00001],[0,7,4]]);
  positionExplosion(parts,'vertical',75);
  const dz = parts.map(({mesh, basePos}) => {
    assert.equal(mesh.position.x, basePos.x);
    assert.equal(mesh.position.y, basePos.y);
    return mesh.position.z - basePos.z;
  });
  assert.ok(dz[0] < dz[1] && dz[1] < dz[2] && dz[3] < dz[4]);
  assert.ok(Math.abs(dz[3] - dz[2]) < 1e-9);
});

test('horizontal mode keeps a wide base centred and moves the whole central key with its switch', () => {
  const parts = fixture([[0,0,0,100],[-30,0,1],[0,0,1],[0,0,2],[25,0,1]]);
  positionExplosion(parts,'vertical',65);
  positionExplosion(parts,'horizontal',65);
  const dx = parts.map(({mesh, basePos}) => {
    assert.equal(mesh.position.y,basePos.y);
    assert.equal(mesh.position.z,basePos.z);
    return mesh.position.x - basePos.x;
  });
  assert.equal(dx[0],0);
  assert.ok(dx[1] < 0 && dx[4] > 0);
  assert.equal(dx[2],dx[3]);
  assert.ok(Math.abs(dx[2]-dx[4]) < 1e-9);
});

test('radial displacement is proportional to the slider and repeated switches do not drift', () => {
  const parts = fixture([[-7,-2,-1],[7,2,1]]);
  positionExplosion(parts,'radial',50);
  const {mesh,basePos} = parts[1];
  const delta = mesh.position.clone().sub(basePos);
  assert.ok(delta.clone().normalize().distanceTo(basePos.clone().normalize()) < 1e-10);
  for (let i = 0; i < 20; i++) {
    for (const mode of ['vertical','horizontal','radial']) positionExplosion(parts,mode,100);
  }
  assert.ok(mesh.position.distanceTo(basePos.clone().addScaledVector(delta,2)) < 1e-10);
  positionExplosion(parts,'horizontal',0);
  for (const part of parts) assert.deepEqual(part.mesh.position,part.basePos);
});

test('world axes remain correct for a rotated and scaled parent, even for concentric parts', () => {
  const parts = fixture([[0,0,0],[0,0,0]], true);
  for (const [mode,axis] of [['vertical','z'],['horizontal','x']]) {
    positionExplosion(parts,mode,85);
    const [a,b] = parts.map(({mesh}) => mesh.getWorldPosition(new Vector3()));
    assert.ok(a[axis] < 0 && b[axis] > 0);
    for (const other of ['x','y','z'].filter(key => key !== axis)) assert.ok(Math.abs(a[other]) < 1e-9);
  }
});

test('one mesh and empty scenes never move', () => {
  const single = fixture([[5,6,7]]);
  for (const parts of [single, []]) {
    for (const mode of ['vertical','horizontal','radial']) positionExplosion(parts,mode,100);
  }
  assert.deepEqual(single[0].mesh.position.toArray(),[5,6,7]);
});
