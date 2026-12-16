import { Box3, Matrix3, Vector3 } from './vendor/three/three.module.min.js';

// Group nearly coincident centres (GLB positions are single precision).
// Equal steps keep thin layers visible even in a shallow assembly.
function layers(centres, axis, tolerance) {
  const ordered = centres.map((point, index) => ({ index, value: point[axis] }))
    .sort((a, b) => a.value - b.value);
  const ranks = [];
  let level = -1, start = -Infinity;
  for (const { index, value } of ordered) {
    if (value - start > tolerance) {
      start = value;
      level++;
    }
    ranks[index] = level;
  }
  if (!level) return null;
  return ranks.map(rank => 2 * rank / level - 1);
}

export function prepareExplosion(parts, bounds) {
  if (parts.length < 2) return;
  const centre = bounds.getCenter(new Vector3());
  const span = bounds.getSize(new Vector3()).length();
  const tolerance = Math.max(span * 1e-5, 1e-7);
  const boxes = parts.map(({ mesh }) => new Box3().setFromObject(mesh));
  const centres = boxes.map(box => box.getCenter(new Vector3()).sub(centre));
  const z = layers(centres, 'z', tolerance);
  const x = layers(centres, 'x', tolerance);
  // Coplanar and concentric assemblies still need a useful order when pulled apart.
  const fallback = x || z || layers(centres, 'y', tolerance) ||
    parts.map((_, index) => 2 * index / (parts.length - 1) - 1);
  const vertical = z || fallback;
  const width = bounds.max.x - bounds.min.x;
  const splitAtCentre = centres.some(p => p.x < -tolerance) && centres.some(p => p.x > tolerance);
  parts.forEach((item, i) => {
    const delta = centres[i];
    // A wide central chassis stays in place. Narrow pieces on the seam,
    // e.g. a keycap and its switch, must travel together with one half.
    let side = Math.sign(fallback[i]);
    if (splitAtCentre) {
      const onSeam = Math.abs(delta.x) <= tolerance;
      const wide = boxes[i].max.x - boxes[i].min.x >= width * 0.5;
      side = onSeam && wide ? 0 : delta.x < -tolerance ? -1 : 1;
    }
    const radial = delta.length() > tolerance ? delta.clone().normalize() : new Vector3(0, 0, 1);
    // The CAD axes are world axes, mesh.position is in the parent's local space.
    const inverse = new Matrix3();
    if (item.mesh.parent) inverse.setFromMatrix4(item.mesh.parent.matrixWorld).invert();
    item.basePos = item.mesh.position.clone();
    item.explosion = {
      vertical: new Vector3(0, 0, vertical[i] * span * 0.72).applyMatrix3(inverse),
      horizontal: new Vector3(side * span * 0.77, 0, 0).applyMatrix3(inverse),
      radial: radial.multiplyScalar(span * 0.65).applyMatrix3(inverse),
    };
  });
}

export function positionExplosion(parts, mode, percent) {
  if (parts.length < 2) return;
  for (const { mesh, basePos, explosion } of parts) {
    mesh.position.copy(basePos).addScaledVector(explosion[mode], percent / 100);
  }
}
