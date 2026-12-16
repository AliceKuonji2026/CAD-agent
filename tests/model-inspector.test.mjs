// Run with node --test tests/model-inspector.test.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import { collectPartGroups, describeModel, parametersForGroups } from '../cadagent/static/model-inspector.js';

const part = (id, name, params) => ({ id, name, params, kind: '独立部件' });
const keys = (specs) => specs.map((spec) => spec.key);

test('a 61-key keyboard groups by component, preserving names, IDs and shared dimensions', () => {
  const names = ['pitch', 'key_gap', 'cap_height', 'case_height', 'border', 'switch_width',
    'magnet_radius', 'switch_height', 'pcb_thickness', 'recess_depth', 'case_radius',
    'edge_radius', 'cap_taper', 'sensor_height', 'magnet_height', 'stem_radius'];
  const parts = [part('case', '键盘底壳', names), part('pcb', '电路板', names)];
  for (let i = 0; i < 61; i++) {
    const key = ['R', 'T', 'Left Shift', 'Space', '/'][i] ?? String(i);
    parts.push(part('housing_r1_k' + i, key + ' 磁轴轴座', names),
      part('sensor_r1_k' + i, key + ' 霍尔传感器', names),
      part('magnet_r1_k' + i, key + ' 永磁体', names),
      part('keycap_r1_k' + i, key + ' 键帽', names));
  }
  const snap = describeModel({
    parts, plan: { part: 'magnetic_switch_keyboard' },
    param_specs: names.map((key) => ({ key, step: 0.5 })),
  });
  assert.deepEqual(keys(snap.param_specs), names);
  for (const spec of snap.param_specs) {
    assert.match(spec.label, /[一-龥]/u);
    assert.equal(spec.unit, 'mm');
    assert.notEqual(spec.group, '其他参数');
    assert.ok(spec.step <= 0.05);
  }
  const groups = [...collectPartGroups(snap.parts, false).values()];
  assert.deepEqual(groups.map((g) => [g.label, g.parts.length]),
    [['键帽', 61], ['磁轴轴座', 61], ['霍尔传感器', 61], ['永磁体', 61]]);
  assert.ok(groups[0].parts.every((member) => member.id.startsWith('keycap_')));
  assert.equal(groups[0].parts[3].name, 'Space 键帽');
  assert.deepEqual(keys(parametersForGroups(snap.param_specs, [groups[0]])),
    ['key_gap', 'cap_height', 'cap_taper', 'stem_radius']);
  assert.deepEqual(keys(parametersForGroups(snap.param_specs, [groups[2]])), ['sensor_height']);
});

test('only shared bindings appear when the script provides precise part parameters', () => {
  const snap = describeModel({
    parts: [part('keycap_a', 'A', ['keycap_height', 'width_a']),
      part('keycap_enter', 'Enter', ['keycap_height', 'width_enter'])],
    param_specs: ['keycap_height', 'width_a', 'width_enter'].map((key) => ({ key })),
  });
  const groups = [...collectPartGroups(snap.parts, false).values()];
  assert.deepEqual(keys(parametersForGroups(snap.param_specs, groups)), ['keycap_height']);
  assert.equal(snap.param_specs[0].label, '键帽高度');
});

test('other models keep their own pitch, labels and bicycle spoke selection', () => {
  const snap = describeModel({
    parts: [part('front_spoke_1', '前轮辐条 1'), part('front_spoke_2', '前轮辐条 2'),
      part('rear_wheel_center', '后轮')],
    param_specs: [{ key: 'pitch' }, { key: 'phoneWidth' }, { key: 'base_width', label: '安装宽度' },
      { key: 'spoke_count' }, { key: 'front_spoke_radius' }, { key: 'rear_spoke_radius' }],
  });
  assert.deepEqual(snap.param_specs.slice(0, 3).map((s) => s.label), ['节距', '手机宽度', '安装宽度']);
  const groups = collectPartGroups(snap.parts, true);
  assert.deepEqual(keys(parametersForGroups(snap.param_specs, [groups.get('spokes:front')])),
    ['spoke_count', 'front_spoke_radius']);
  assert.deepEqual(keys(parametersForGroups(snap.param_specs, [...groups.values()])),
    ['spoke_count', 'front_spoke_radius', 'rear_spoke_radius']);
});

test('185-body keyboard selects full switches independently of magnets and keycaps', () => {
  const names = ['pitch', 'key_gap', 'key_height', 'case_margin', 'case_height', 'corner_radius',
    'plate_thickness', 'switch_size', 'switch_height', 'stem_height', 'case_wall', 'recess_depth',
    'magnet_radius', 'magnet_height', 'key_fillet', 'key_taper'];
  const parts = [part('case', '石墨蓝底壳', names), part('plate', '金属定位板', names)];
  for (let i = 0; i < 61; i++) {
    const key = ['Esc', 'R', '/', '右Shift', '左Ctrl', 'Space'][i] ?? String(i);
    parts.push(part(i % 2 ? 'switch_' + i : 'component_' + i, key + ' 磁轴', names),
      part('magnet_' + i, key + ' 永磁体', names), part('key_' + i, key + ' 键帽', names));
  }
  const snap = describeModel({ parts, param_specs: names.map((key) => ({ key })) });
  assert.ok(snap.param_specs.every((s) => s.group !== '其他参数' && s.unit === 'mm'));
  const groups = collectPartGroups(snap.parts, false);
  assert.deepEqual([...groups.values()].map((g) => [g.label, g.parts.length]),
    [['键帽', 61], ['磁轴', 61], ['永磁体', 61]]);
  const selected = groups.get('name:磁轴');
  assert.ok(selected.parts.every((p) => p.name.endsWith(' 磁轴')));
  assert.deepEqual(keys(parametersForGroups(snap.param_specs, [selected])),
    ['switch_size', 'switch_height', 'stem_height']);
  assert.deepEqual(keys(parametersForGroups(snap.param_specs, [groups.get('name:键帽')])),
    ['key_gap', 'key_height', 'key_fillet', 'key_taper']);
});
