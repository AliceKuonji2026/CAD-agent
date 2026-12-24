import { drawMist } from './mist.js';

// Render the original 雾港 artwork once, behind both Three.js views.
document.getElementById('scenery').append(drawMist());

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

// Project the model's world axes into the current camera frame. Repaint only
// when OrbitControls changes the view, including rotations in comparison mode.
export function bindOrientation(view) {
  const ns = 'http://www.w3.org/2000/svg';
  const dial = document.createElementNS(ns, 'svg');
  dial.setAttribute('viewBox', '-35 -35 70 70');
  dial.setAttribute('class', 'orientation');
  dial.setAttribute('aria-hidden', 'true');
  const axes = Array.from('XYZ', name => {
    const line = document.createElementNS(ns, 'line');
    const label = document.createElementNS(ns, 'text');
    label.textContent = name;
    dial.append(line, label);
    return { line, label };
  });
  view.container.append(dial);
  const update = () => {
    view.camera.updateMatrixWorld();
    const matrix = view.camera.matrixWorldInverse.elements;
    axes.forEach(({line, label}, axis) => {
      const x = matrix[4 * axis], y = -matrix[4 * axis + 1];
      const length = Math.hypot(x, y);
      // Suppress nearly head-on axes so the label never sits at the origin.
      label.style.display = length < .16 ? 'none' : '';
      const offset = 21 + 8 / Math.max(.16, length);
      line.setAttribute('x2', 21 * x);
      line.setAttribute('y2', 21 * y);
      label.setAttribute('x', offset * x);
      label.setAttribute('y', offset * y);
    });
  };
  view.controls.addEventListener('change', update);
  update();
}

// Use only the preview and validation returned for this exact version.
// A branch's parameter changes are relative to its parent, not the newest save.
export function appendVersionCard(box, snap, name, changes, preview) {
  if (!snap.model_url || snap.status !== 'model_ready') return;
  const message = box.lastElementChild;
  if (!message?.matches('.msg.agent:not(.err)') || message.querySelector('.version-card')) return;
  const card = document.createElement('div');
  card.className = 'version-card';
  // Take a small copy immediately after WebGL renders, without enabling
  // preserveDrawingBuffer or keeping a full-size screenshot in chat history.
  const thumb = document.createElement('canvas');
  thumb.width = 212;
  thumb.height = 136;
  thumb.setAttribute('aria-hidden', 'true');
  const scale = Math.min(thumb.width / preview.width, thumb.height / preview.height);
  const width = preview.width * scale, height = preview.height * scale;
  thumb.getContext('2d')?.drawImage(preview, (thumb.width-width)/2, (thumb.height-height)/2, width, height);
  const title = document.createElement('div');
  const caption = document.createElement('strong');
  caption.textContent = name + ' · v' + snap.version;
  title.append(caption);
  if (snap.validation?.passed === true) {
    const status = document.createElement('small');
    status.textContent = '✓  校验通过';
    title.append(status);
  }
  card.append(thumb, title);
  if (changes.length) {
    const diff = document.createElement('div');
    diff.className = 'version-diff';
    diff.textContent = changes[0] + (changes.length > 1 ? ' 等 ' + changes.length + ' 项' : '');
    diff.title = changes.join('\n');
    card.append(diff);
  }
  message.append(card);
  box.scrollTop = box.scrollHeight;
}
