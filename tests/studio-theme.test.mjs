import test from 'node:test';
import assert from 'node:assert/strict';
import { computeAdaptiveGridSpec, normalizeTheme, preferGrid, viewportPalette } from '../cadagent/static/theme.js';
import { exportFiles, formats } from '../cadagent/static/studio-export.js';

test('a missing or unknown stored theme restores Mist, all four names round-trip', () => {
  for (const name of ['mist', 'obsidian', 'paper', 'blueprint']) assert.equal(normalizeTheme(name), name);
  for (const invalid of [null, '', 'auto', 'constructor']) assert.equal(normalizeTheme(invalid), 'mist');
});

test('an explicit grid choice survives a change of theme', () => {
  for (const theme of ['mist', 'obsidian', 'paper', 'blueprint']) {
    assert.equal(preferGrid(theme), ['obsidian', 'blueprint'].includes(theme));
    assert.equal(preferGrid(theme, 'off'), false);
    assert.equal(preferGrid(theme, 'on'), true);
  }
});

test('grid, outlines, selection and clipping use the active CSS palette', () => {
  const palette = viewportPalette({ getPropertyValue(name) {
    return name.endsWith('opacity') ? ' .45 ' : ' ' + name + ' ';
  }});
  assert.equal(palette.gridOpacity, .45);
  assert.equal(palette.clipOpacity, .45);
  assert.equal(palette.major, '--grid-major');
  assert.equal(palette.edge, '--edge');
  assert.equal(palette.selection, '--selection');
  assert.equal(palette.rim, '--clip-rim');
});

test('only available exports are offered and old cards keep their version and session', () => {
  const snapshot = { session_id: 'session', version: 1, artifacts: { step: '/one.step', stl: null } };
  const old = exportFiles(snapshot);
  snapshot.version = 4;
  snapshot.artifacts = { step: '/four.step', stl: '/four.stl', scadpkg: '/four.scadpkg', views_4panel: '/four.png', source: '/four.zip' };
  assert.deepEqual(old, [{ ...formats[0], url: '/one.step', version: 1, session: 'session' }]);
  assert.deepEqual(exportFiles(snapshot).map(f => f.url), ['/four.step', '/four.stl', '/four.scadpkg', '/four.png', '/four.zip']);
  assert.deepEqual(exportFiles(null), []);
  assert.deepEqual(exportFiles({ version: 0, artifacts: snapshot.artifacts }), []);
});

test('adaptive grid scales generously with model bounds and camera distance', () => {
  const empty = computeAdaptiveGridSpec(null, 0);
  assert.ok(empty.size >= 800);
  assert.equal(empty.floorZ, 0);

  const bikeBounds = {
    min: { x: -400, y: -260, z: -15 },
    max: { x: 1400, y: 260, z: 1050 },
  };
  const bikeSpec = computeAdaptiveGridSpec(bikeBounds, 1200);
  assert.ok(bikeSpec.size >= 1800 * 3, `expected large bike grid, got ${bikeSpec.size}`);
  assert.equal(bikeSpec.floorZ, -15);
  assert.equal(bikeSpec.centerX, 500);

  const zoomedOut = computeAdaptiveGridSpec(bikeBounds, 6000);
  assert.ok(zoomedOut.size > bikeSpec.size, `expected ${zoomedOut.size} > ${bikeSpec.size}`);
});
