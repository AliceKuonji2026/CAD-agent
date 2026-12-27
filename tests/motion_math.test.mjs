import test from 'node:test';
import assert from 'node:assert/strict';

import {
  catmullRom3,
  evalTrackPose,
  quatRotateVec3,
} from '../cadagent/static/motion-math.js';
import { collectPartGroups } from '../cadagent/static/model-inspector.js';

test('catmullRom3 tracks 5-deg sampled circle midpoint within 0.001 mm', () => {
  const R = 40.0;
  const pt = (deg) => {
    const rad = (deg * Math.PI) / 180;
    return [R * Math.cos(rad), R * Math.sin(rad), 0];
  };
  const p = catmullRom3(pt(-5), pt(0), pt(5), pt(10), 0.5);
  const expected = pt(2.5);
  const err = Math.hypot(p[0] - expected[0], p[1] - expected[1], p[2] - expected[2]);
  assert.ok(err < 0.001, `midpoint radial drift too large: ${err}`);
});

test('evalTrackPose preserves identity at dq=0 and wraps smoothly across N-1 -> 0', () => {
  const N = 24;
  const R = 50.0;
  const origins = [];
  const quats = [];
  for (let i = 0; i < N; i += 1) {
    const phi = (2 * Math.PI * i) / N;
    origins.push([R * Math.cos(phi), 45.0, R * Math.sin(phi)]);
    // Pure Y-axis rotation quaternion q = [0, sin(-phi/2), 0, cos(-phi/2)]
    quats.push([0, Math.sin(-phi / 2), 0, Math.cos(-phi / 2)]);
  }
  const track = { origins, quats };
  const rate = 1.0 / 15.0; // 1 link per 15 deg

  const atZero = evalTrackPose(track, 0, rate, 0);
  assert.ok(Math.hypot(...atZero.pos) < 1e-6);

  // Advance link N-1 by 1.5 links -> wraps smoothly to 0.5 links along track
  const wrapped = evalTrackPose(track, N - 1, rate, 1.5 * 15.0);
  const mappedOrigin = quatRotateVec3(wrapped.quatDelta, origins[N - 1]);
  const finalPt = [
    mappedOrigin[0] + wrapped.pos[0],
    mappedOrigin[1] + wrapped.pos[1],
    mappedOrigin[2] + wrapped.pos[2],
  ];
  assert.ok(
    Math.hypot(finalPt[0] - wrapped.origin[0], finalPt[1] - wrapped.origin[1], finalPt[2] - wrapped.origin[2]) < 1e-4,
  );
  const midPhi = (2 * Math.PI * 0.5) / N;
  const radial = Math.hypot(finalPt[0], finalPt[2]);
  assert.ok(Math.abs(radial - R) < 0.05, `radial=${radial} expected=${R}`);
  assert.ok(Math.abs(Math.atan2(finalPt[2], finalPt[0]) - midPhi) < 0.02);
});

test('collectPartGroups collapses numbered chain links into a single UI group', () => {
  const parts = [
    { id: '__all__', name: '整体模型', kind: '整体' },
    { id: 'frame', name: '菱形车架', kind: '独立部件' },
    { id: 'chain_link_0', name: '链节 1', kind: '独立部件' },
    { id: 'chain_link_1', name: '链节 2', kind: '独立部件' },
    { id: 'chain_link_2', name: '链节 3', kind: '独立部件' },
  ];
  const groups = collectPartGroups(parts, false);
  assert.equal(groups.has('name:链节'), true);
  assert.equal(groups.get('name:链节').parts.length, 3);
});
