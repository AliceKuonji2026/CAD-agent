import test from 'node:test';
import assert from 'node:assert/strict';
import { invalidParameter, parameterMatches, validParameterValue } from '../cadagent/static/param-panel.js';

const size = { key: 'switch_size', group: '磁轴', label: '轴体边长', min: 1, max: 20, unit: 'mm' };
const count = { key: 'spoke_count', group: '前轮', label: '辐条数', min: 8, max: 36, unit: '个' };
const specs = [size, count];

test('parameter search matches group, Chinese label, key and multiple words', () => {
  for (const query of ['磁轴', '边长', 'SWITCH_SIZE', ' 磁轴  size ', 'ＳＷＩＴＣＨ']) {
    assert.deepEqual(specs.filter(spec => parameterMatches(spec, query)), [size]);
  }
  assert.deepEqual(specs.filter(spec => parameterMatches(spec, '  ')), specs);
  assert.deepEqual(specs.filter(spec => parameterMatches(spec, '辐条 磁轴')), []);
  assert.equal(parameterMatches(size, '.*'), false);
});

test('all drafts are validated even when the search has hidden an invalid edit', () => {
  const drafts = new Map([['switch_size', '13.5'], ['spoke_count', '8.5']]);
  const visible = specs.filter(spec => parameterMatches(spec, '边长'));
  assert.equal(invalidParameter(visible, drafts), undefined);
  assert.equal(invalidParameter(specs, drafts), count);
  drafts.set('spoke_count', '9');
  assert.equal(invalidParameter(specs, drafts), undefined);
  assert.equal(drafts.get('switch_size'), '13.5');
});

test('empty, malformed and out-of-range edits block rebuilding, exact limits are valid', () => {
  const offset = { min: -1, max: 1, unit: 'mm' };
  for (const raw of ['', ' ', null, '1e', '-', 'Infinity', '1.1', '-2']) {
    assert.equal(validParameterValue(offset, raw), false);
  }
  for (const raw of ['-1', '0', '.05', '1']) assert.equal(validParameterValue(offset, raw), true);
});
