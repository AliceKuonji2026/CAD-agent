export function catmullRomScalar(p0, p1, p2, p3, t) {
  const t2 = t * t;
  const t3 = t2 * t;
  return 0.5 * (
    (2 * p1)
    + (-p0 + p2) * t
    + (2 * p0 - 5 * p1 + 4 * p2 - p3) * t2
    + (-p0 + 3 * p1 - 3 * p2 + p3) * t3
  );
}

export function catmullRom3(p0, p1, p2, p3, t) {
  return [
    catmullRomScalar(p0[0], p1[0], p2[0], p3[0], t),
    catmullRomScalar(p0[1], p1[1], p2[1], p3[1], t),
    catmullRomScalar(p0[2], p1[2], p2[2], p3[2], t),
  ];
}

export function quatNorm(q) {
  const len = Math.hypot(q[0], q[1], q[2], q[3]) || 1;
  return [q[0] / len, q[1] / len, q[2] / len, q[3] / len];
}

export function quatConj(q) {
  return [-q[0], -q[1], -q[2], q[3]];
}

export function quatMul(a, b) {
  const [ax, ay, az, aw] = a;
  const [bx, by, bz, bw] = b;
  return [
    aw * bx + ax * bw + ay * bz - az * by,
    aw * by - ax * bz + ay * bw + az * bx,
    aw * bz + ax * by - ay * bx + az * bw,
    aw * bw - ax * bx - ay * by - az * bz,
  ];
}

export function quatSlerp(qa, qb, t) {
  let [ax, ay, az, aw] = quatNorm(qa);
  let [bx, by, bz, bw] = quatNorm(qb);
  let dot = ax * bx + ay * by + az * bz + aw * bw;
  if (dot < 0) {
    dot = -dot;
    bx = -bx; by = -by; bz = -bz; bw = -bw;
  }
  if (dot > 0.9995) {
    return quatNorm([
      ax + (bx - ax) * t,
      ay + (by - ay) * t,
      az + (bz - az) * t,
      aw + (bw - aw) * t,
    ]);
  }
  const theta0 = Math.acos(Math.min(1, Math.max(-1, dot)));
  const theta = theta0 * t;
  const sin0 = Math.sin(theta0);
  const s0 = Math.cos(theta) - (dot * Math.sin(theta)) / sin0;
  const s1 = Math.sin(theta) / sin0;
  return quatNorm([
    s0 * ax + s1 * bx,
    s0 * ay + s1 * by,
    s0 * az + s1 * bz,
    s0 * aw + s1 * bw,
  ]);
}

export function quatRotateVec3(q, v) {
  const [qx, qy, qz, qw] = q;
  const [vx, vy, vz] = v;
  const ix = qw * vx + qy * vz - qz * vy;
  const iy = qw * vy + qz * vx - qx * vz;
  const iz = qw * vz + qx * vy - qy * vx;
  const iw = -qx * vx - qy * vy - qz * vz;
  return [
    ix * qw + iw * -qx + iy * -qz - iz * -qy,
    iy * qw + iw * -qy + iz * -qx - ix * -qz,
    iz * qw + iw * -qz + ix * -qy - iy * -qx,
  ];
}

export function evalTrackPose(track, index, rate, dq) {
  const origins = track.origins;
  const quats = track.quats;
  const n = origins.length;
  const raw = index + rate * dq;
  const u = ((raw % n) + n) % n;
  const i0 = Math.floor(u) % n;
  const frac = u - Math.floor(u);
  const iPrev = (i0 - 1 + n) % n;
  const i1 = (i0 + 1) % n;
  const iNext = (i0 + 2) % n;

  const origin = catmullRom3(origins[iPrev], origins[i0], origins[i1], origins[iNext], frac);
  const targetQ = quatSlerp(quats[i0], quats[i1], frac);
  const quatDelta = quatMul(targetQ, quatConj(quats[index]));
  const rotatedBase = quatRotateVec3(quatDelta, origins[index]);
  const pos = [
    origin[0] - rotatedBase[0],
    origin[1] - rotatedBase[1],
    origin[2] - rotatedBase[2],
  ];
  return { origin, quatDelta, pos };
}
