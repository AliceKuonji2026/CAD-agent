import test from 'node:test';
import assert from 'node:assert/strict';
import {parameterChanges, selectVersion, versionChoices} from '../cadagent/static/version-comparison.js';

const keys = [
  {key: 'key_height', label: '键帽高度', unit: 'mm'},
  {key: 'switch_size', label: '磁轴边长', unit: 'mm'},
];
const version = (id, size, height) => ({
  version: id, model_url: '/v' + id + '/preview.glb', params: {switch_size: size, key_height: height},
});

test('default is the two latest models, each label describes its own change', () => {
  const items = [version(4, 13.5, 12), version(1, 14, 9), version(3, 13.5, 10), version(2, 13.5, 9)];
  const list = versionChoices({versions: items, param_specs: keys});
  assert.deepEqual(list.slice(-2).map(item => item.version), [3, 4]);
  assert.equal(list[0].label, 'v1 · 初始模型');
  assert.equal(list[1].label, 'v2 · 磁轴边长 14 → 13.5 mm');
  assert.equal(list[3].label, 'v4 · 键帽高度 10 → 12 mm');
  assert.equal(items[0].version, 4);
  assert.deepEqual(parameterChanges(list[0].params, list[3].params, keys),
    ['磁轴边长 14 → 13.5 mm', '键帽高度 9 → 12 mm']);
  assert.deepEqual(parameterChanges(list[3].params, list[0].params, keys),
    ['磁轴边长 13.5 → 14 mm', '键帽高度 12 → 9 mm']);
});

test('either side can be historical and duplicate selection swaps sides', () => {
  const pair = selectVersion([3, 4], 0, 1);
  assert.deepEqual(pair, [1, 4]);
  assert.deepEqual(selectVersion(pair, 1, 2), [1, 2]);
  assert.deepEqual(selectVersion(pair, 0, 4), [4, 1]);
  assert.deepEqual(selectVersion(pair, 1, 1), [4, 1]);
});

test('old snapshots, gaps, and missing metadata do not invent model versions or changes', () => {
  assert.deepEqual(versionChoices({}), []);
  const old = {prev_version: 2, prev_model_url: 'a', version: 4, model_url: 'b'};
  assert.deepEqual(versionChoices(old).map(item => item.version), [2, 4]);
  assert.deepEqual(versionChoices({...old, versions: []}), []);
  const rows = versionChoices({versions: [version(10, 12, 9), {version: 3}, version(2, 14, 9)]});
  assert.deepEqual(rows.map(item => item.version), [2, 10]);
  assert.deepEqual(parameterChanges({}, rows[1].params, keys), []);
});

test('branch label describes changes against its source, without reordering history', () => {
  const list = versionChoices({
    versions: [version(1, 14, 9), version(4, 13.5, 12), {...version(5, 14, 10.5), parent_version: 1}],
    param_specs: keys,
  });
  assert.equal(list[2].label, 'v5（基于 v1） · 键帽高度 9 → 10.5 mm');
  assert.deepEqual(list.map(item => item.version), [1, 4, 5]);
});
