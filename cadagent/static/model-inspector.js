const parameterLabels = new Map([
  ['wheel_radius', ['轮胎半径', 'mm', '轮组']],
  ['tire_section_radius', ['轮胎截面半径', 'mm', '轮组']],
  ['hub_width', ['花鼓宽度', 'mm', '轮组']],
  ['wheelbase', ['前后轮轴距', 'mm', '车架']],
  ['spoke_count', ['每轮辐条数', '个', '轮组']],
  ['frame_tube_radius', ['车架管半径', 'mm', '车架']],
  ['rear_dropout_half_width', ['后叉端半宽', 'mm', '车架']],
  ['front_dropout_half_width', ['前叉端半宽', 'mm', '车架']],
  ['bottom_bracket_x', ['中轴纵向位置', 'mm', '车架']],
  ['bottom_bracket_drop', ['中轴低于轮轴的距离', 'mm', '车架']],
  ['seat_cluster_x', ['车架座管顶端纵向位置', 'mm', '车架']],
  ['seat_cluster_rise', ['车架座管顶端相对轮轴高度', 'mm', '车架']],
  ['saddle_extension', ['座管伸出量', 'mm', '车座']],
  ['saddle_height', ['鞍座高度', 'mm', '车座']],
  ['saddle_width', ['鞍座宽度', 'mm', '车座']],
  ['handlebar_width', ['车把宽度', 'mm', '车把']],
  ['handlebar_rise', ['车把抬升量', 'mm', '车把']],
  ['crank_length', ['曲柄长度', 'mm', '传动']],
  ['base_w', ['底座宽度', 'mm', '底座']],
  ['base_d', ['底座深度', 'mm', '底座']],
  ['base_t', ['底座厚度', 'mm', '底座']],
  ['support_h', ['支撑高度', 'mm', '支撑']],
  ['support_t', ['支撑厚度', 'mm', '支撑']],
  ['angle', ['角度', '°', '支撑']],
  ['lip_h', ['挡边高度', 'mm', '支撑']],
  ['lip_t', ['挡边厚度', 'mm', '支撑']],
  ['notch_w', ['缺口宽度', 'mm', '孔槽']],
  ['notch_h', ['缺口高度', 'mm', '孔槽']],
  ['slot_w', ['槽宽', 'mm', '孔槽']],
  ['slot_l', ['槽长', 'mm', '孔槽']],
  ['slot_d', ['槽深', 'mm', '孔槽']],
  ['length', ['长度', 'mm', '外形尺寸']],
  ['width', ['宽度', 'mm', '外形尺寸']],
  ['height', ['高度', 'mm', '外形尺寸']],
  ['thickness', ['厚度', 'mm', '外形尺寸']],
  ['L', ['长度', 'mm', '外形尺寸']],
  ['W', ['宽度', 'mm', '外形尺寸']],
  ['H', ['高度', 'mm', '外形尺寸']],
  ['T', ['厚度', 'mm', '外形尺寸']],
  ['t', ['壁厚', 'mm', '外形尺寸']],
  ['R', ['外半径', 'mm', '外形尺寸']],
  ['outer_diameter', ['外径', 'mm', '外形尺寸']],
  ['bore_diameter', ['内孔直径', 'mm', '孔槽']],
  ['ball_diameter', ['滚珠直径', 'mm', '滚珠']],
  ['center_hole_diameter', ['中心孔直径', 'mm', '孔槽']],
  ['pitch_circle_diameter', ['分度圆直径', 'mm', '孔槽']],
  ['bolt_hole_count', ['螺栓孔数量', '个', '孔槽']],
  ['bolt_hole_diameter', ['螺栓孔直径', 'mm', '孔槽']],
  ['bore_r', ['中心孔半径', 'mm', '孔槽']],
  ['bolt_r', ['螺栓孔分布圆半径', 'mm', '孔槽']],
  ['bolt_hole_r', ['螺栓孔半径', 'mm', '孔槽']],
  ['hole_r', ['孔半径', 'mm', '孔槽']],
]);

// These names depend on context. A pitch on a gear is not a key spacing.
const keyboardDimensions = new Map([
  ['pitch', ['按键中心距', '键盘布局']],
  ['key_pitch', ['按键中心距', '键盘布局']],
  ['key_gap', ['键帽间隙', '键帽']],
  ['key_height', ['键帽高度', '键帽']],
  ['key_taper', ['键帽单侧收窄量', '键帽']],
  ['key_fillet', ['键帽圆角半径', '键帽']],
  ['cap_gap', ['键帽间隙', '键帽']],
  ['cap_height', ['键帽高度', '键帽']],
  ['cap_width', ['键帽宽度', '键帽']],
  ['cap_depth', ['键帽深度', '键帽']],
  ['cap_taper', ['键帽顶部收窄量', '键帽']],
  ['stem_radius', ['键帽连接柱半径', '键帽']],
  ['case_height', ['底壳高度', '底壳']],
  ['case_margin', ['底壳边距', '底壳']],
  ['case_wall', ['底壳壁厚', '底壳']],
  ['corner_radius', ['底壳圆角半径', '底壳']],
  ['plate_thickness', ['定位板厚度', '定位板']],
  ['border', ['边框宽度', '底壳']],
  ['recess_depth', ['内腔深度', '底壳']],
  ['case_radius', ['底壳圆角半径', '底壳']],
  ['edge_radius', ['边缘圆角半径', '底壳']],
  ['pcb_thickness', ['电路板厚度', '电路板']],
  ['switch_width', ['轴座宽度', '磁轴轴座']],
  ['switch_height', ['轴座高度', '磁轴轴座']],
  ['sensor_height', ['传感器高度', '霍尔传感器']],
  ['magnet_radius', ['磁体半径', '永磁体']],
  ['magnet_height', ['磁体高度', '永磁体']],
]);

// Some assemblies model the complete switch instead of separate housings.
const switchDimensions = new Map([
  ['switch_size', ['磁轴边长', '磁轴']],
  ['switch_width', ['磁轴宽度', '磁轴']],
  ['switch_height', ['磁轴高度', '磁轴']],
  ['stem_height', ['轴心高度', '磁轴']],
]);

const keycapPattern = /键帽|(?:^|[\s_.-])key[_ -]?caps?(?=$|[\s_.-]|\d)/i;
const keyboardParts = [
  ['键帽', keycapPattern],
  ['磁轴轴座', /磁轴轴座|轴座|(?:^|[\s_.-])(?:switch[_ -]?)?housing(?:$|[\s_.-])/i],
  ['霍尔传感器', /霍尔传感器|(?:^|[\s_.-])sensor(?:$|[\s_.-])/i],
  ['永磁体', /永磁体|(?:^|[\s_.-])magnet(?:$|[\s_.-])/i],
  ['定位板', /定位板|^plate\b/i],
  ['电路板', /电路板|^pcb\b/i],
  ['底壳', /底壳|^case\b/i],
  ['磁轴', /磁轴(?:轴体)?(?=$|[\s_.#＃-]|\d)|(?:^|[\s_.-])switch(?:es)?(?=$|[\s_.-]|\d)/i],
];

// Generated scripts can introduce new names. Translate recognizable compounds
// without changing their keys, and keep unrecognized tokens distinguishable.
const terms = new Map(Object.entries({
  phone: '手机', support: '支撑', side: '侧边', slot: '槽', lip: '挡边', seat: '承托',
  front: '前', rear: '后', back: '背板', base: '底座', top: '顶部', bottom: '底部',
  inner: '内', outer: '外', center: '中心', left: '左', right: '右', wall: '壁',
  body: '主体', shell: '外壳', case: '外壳', cover: '盖板', plate: '板', frame: '框架',
  shaft: '轴', bolt: '螺栓', screw: '螺钉', hole: '孔', wheel: '轮', spoke: '辐条',
  key: '按键', keycap: '键帽', cap: '盖', spring: '弹簧', pcb: '电路板', pitch: '节距',
  chamfer: '倒角', fillet: '圆角', edge: '边缘', corner: '转角', depth: '深度',
  length: '长度', width: '宽度', height: '高度', thickness: '厚度', radius: '半径',
  diameter: '直径', offset: '偏移量', gap: '间隙', spacing: '间距', clearance: '间隙',
  margin: '余量', extension: '伸出量', size: '尺寸', angle: '角度', count: '数量',
  x: 'X', y: 'Y', z: 'Z', w: '宽度', h: '高度', l: '长度', t: '厚度', r: '半径',
}));

function parameterDetails(spec, keyboard, hasSwitches) {
  const key = spec.key.replace(/([a-z])([A-Z])/g, '$1_$2').toLowerCase();
  const dimension = (hasSwitches && switchDimensions.get(key))
    || (keyboard && keyboardDimensions.get(key.replace(/^keycap_/, 'cap_')));
  const words = key.split(/[_-]+/);
  const suffix = words.at(-1);
  const unit = suffix === 'count' ? '个' : suffix === 'angle' ? '°'
    : /^(length|width|height|thickness|radius|diameter|depth|gap|clearance|extension|margin)$/.test(suffix) ? 'mm' : '';
  const label = words.some((word) => terms.has(word))
    ? words.map((word) => terms.get(word) ?? word).join('') : spec.key;
  const [name, units, group] = dimension ? [dimension[0], 'mm', dimension[1]]
    : parameterLabels.get(spec.key) || parameterLabels.get(key) || [label, unit, '其他参数'];
  // A coarse server step can round 19.05 mm or 1.3 mm on initial display.
  const step = dimension ? Math.min(spec.step ?? 0.05, 0.05) : spec.step;
  return { ...spec, step, label: spec.label || name, unit: spec.unit || units, group: spec.group || group };
}

export function describeModel(snap) {
  const parts = snap.parts || [];
  const keyboard = /keyboard|键盘/i.test(snap.plan?.part)
    || parts.some((part) => part.kind === '独立部件' && keycapPattern.test(part.id + ' ' + part.name));
  const families = new Map();
  if (keyboard) {
    for (const part of parts) {
      if (part.kind !== '独立部件') continue;
      const family = keyboardParts.find(([, pattern]) => pattern.test(part.id + ' ' + part.name))?.[0];
      if (family) families.set(part.id, family);
    }
  }
  const hasSwitches = [...families.values()].includes('磁轴');
  const specs = (snap.param_specs || []).map((spec) => parameterDetails(spec, keyboard, hasSwitches));
  const described = parts.map((part) => {
    if (part.id === '__all__' && snap.plan?.part === 'magnetic_switch_keyboard') {
      return { ...part, name: '整体模型 · 磁轴键盘' };
    }
    const family = families.get(part.id);
    if (!family) return part;
    // Repeated script instances often inherit the whole parameter list.
    // Preserve explicit bindings, otherwise expose just the family's dimensions.
    const shared = specs.filter((spec) => spec.group === family).map((spec) => spec.key);
    const explicit = part.params?.length && part.params.length < specs.length;
    return { ...part, family, params: explicit || !shared.length ? part.params : shared };
  });
  return { ...snap, parts: described, param_specs: specs };
}

export const spokeParameter = /^(?:(front|rear)(?:_wheel)?_)?spokes?(?:_|$)/i;

export function collectPartGroups(parts, hasSpokeParameters) {
  const groups = new Map();
  const wheelCenters = new Map();
  for (const part of parts) {
    if (part.kind !== '独立部件') continue;
    const centerSide = part.id.match(/^(front|rear)_wheel_center$/i)?.[1]?.toLowerCase();
    if (centerSide && hasSpokeParameters) {
      wheelCenters.set(centerSide, part);
      continue;
    }
    const position = part.name.match(/^([前后])轮辐条(?:\s*[#＃]?\s*\d+)?$/u)?.[1];
    const side = part.id.match(/^(front|rear)(?:[_-]wheel)?[_-]spokes?[_.-]?\d+$/i)?.[1]?.toLowerCase()
      || (position === '前' ? 'front' : position === '后' ? 'rear' : '');
    const label = side ? (side === 'front' ? '前轮辐条' : '后轮辐条')
      : part.family || part.name.replace(/\s*[#＃]?\s*\d+\s*$/u, '').trim();
    if (!label) continue;
    const key = side ? `spokes:${side}` : `name:${label}`;
    if (!groups.has(key)) groups.set(key, { key, label, side, family: part.family, parts: [] });
    groups.get(key).parts.push(part);
  }
  for (const [side, part] of wheelCenters) {
    const key = `spokes:${side}`;
    if (groups.has(key)) continue;
    const label = side === 'front' ? '前轮辐条' : '后轮辐条';
    groups.set(key, { key, label, side, parts: [part], fused: true });
  }
  return new Map([...groups].filter(([, g]) => g.parts.length > 1 || g.fused)
    .sort(([, a], [, b]) => Number(b.family === '键帽') - Number(a.family === '键帽')));
}

export function parametersForGroups(specs, groups) {
  if (!groups.length) return specs;
  const sides = new Set(groups.map((group) => group.side));
  if (!sides.has('')) {
    return specs.filter((spec) => {
      const match = spec.key.match(spokeParameter);
      return match && (!match[1] || sides.has(match[1].toLowerCase()));
    });
  }
  const members = groups.flatMap((group) => group.parts);
  return specs.filter((spec) => members.every((part) =>
    part.params?.includes(spec.key) && (part.params.length < specs.length || (part.family && part.family === spec.group)),
  ));
}
