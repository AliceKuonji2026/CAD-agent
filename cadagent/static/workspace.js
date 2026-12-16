import { drawMist } from './mist.js';

// Render the original 雾港 artwork once, behind both Three.js views.
document.getElementById('scenery').append(drawMist());

const grid = document.getElementById('showGrid');
const gridKey = 'cad-agent.grid.v1';
try {
  const saved = localStorage.getItem(gridKey);
  // Keep the independent grid setting from the former background picker.
  grid.checked = saved === null
    ? JSON.parse(localStorage.getItem('cad-agent.canvasBackground.v1'))?.grid === true
    : saved === 'on';
} catch { /* Local storage is optional in desktop webviews. */ }
grid.addEventListener('change', () => {
  try { localStorage.setItem(gridKey, grid.checked ? 'on' : 'off'); } catch {}
});

const partLabels = new Map([
  ['phone_stand','手机支架'], ['flange_plate','法兰盘'], ['mouse','鼠标'],
  ['open_box','开口盒'], ['l_bracket','L 型支架'], ['bicycle','自行车']
]);

export function titleForModel(snap) {
  const title = document.querySelector('.model-title');
  title.hidden = !snap.model_url;
  if (title.hidden) return;
  const overall = snap.parts?.find(p => p.id === '__all__');
  const label = overall?.name?.replace(/^整体模型[\s·(（]*/u, '').replace(/[)）]$/u,'');
  const name = partLabels.get(label) || label || snap.plan?.part || '当前模型';
  if (overall && partLabels.has(label)) overall.name = '整体模型 · ' + name;
  const nameEl = title.querySelector('h2');
  nameEl.textContent = name.replaceAll('_',' ');
  nameEl.title = name;
  const parts = (snap.parts || []).filter(p => p.kind === '独立部件').length;
  title.querySelector('span').textContent = parts > 1 ? `装配体 · ${parts} 个部件` : '单个零件';
}

export function addGroupIcon(button, label, count) {
  const ids = new Map([['键帽','key'],['磁轴','switch'],['永磁体','magnet'],['磁轴轴座','switch'],['定位板','plate']]);
  const id = ids.get(label) || 'layers';
  button.innerHTML = '<svg class="icon" aria-hidden="true"><use href="#ico-'+id+'"/></svg>';
  const name = document.createElement('span');
  name.textContent = label;
  const total = document.createElement('small');
  total.textContent = count;
  button.append(name, total);
}

export function setFill(input) {
  const pct=100*(+input.value - +input.min)/(+input.max - +input.min || 1);
  input.style.setProperty('--fill', pct+'%');
}

for (const range of document.querySelectorAll('input[type=range]')) {
  setFill(range);
  range.addEventListener('input',()=>setFill(range));
}
