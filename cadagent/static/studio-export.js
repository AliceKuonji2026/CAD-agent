// The menu uses the active version. A completed run card keeps its own version
// so a previous result is still exportable after the user edits the model.
export const formats = [
  { id: 'downloadStep', key: 'step', name: 'model.step', label: 'CAD 编辑' },
  { id: 'downloadStl', key: 'stl', name: 'model.stl', label: '3D 打印网格' },
  { id: 'downloadPackage', key: 'scadpkg', name: 'model.scadpkg', label: 'SimpleCAD 产品包' },
  { id: 'downloadViews', key: 'views_4panel', name: 'views_4panel.png', label: '四视图检查图' },
  { id: 'downloadSource', key: 'source', name: 'parametric_source.zip', label: '参数化源码（独立重建）' },
];

export function exportFiles(snapshot) {
  if (!snapshot?.version) return [];
  return formats.flatMap(format => {
    const url = snapshot.artifacts?.[format.key];
    return url ? [{ ...format, url, version: snapshot.version, session: snapshot.session_id }] : [];
  });
}

export function setupExports(state) {
  const el = id => document.getElementById(id);
  const trigger = el('exportBtn');
  const options = el('exportOptions');
  const picker = trigger.parentElement;
  const dialog = el('downloadDialog');
  const confirm = el('confirmDownloadBtn');
  const preview = el('viewsDialog');
  const image = preview.querySelector('img');
  preview.addEventListener('close', () => image.removeAttribute('src'));
  const dismiss = () => dialog.close();
  el('closeDownloadBtn').onclick = el('cancelDownloadBtn').onclick = dismiss;
  dialog.addEventListener('close', () => { confirm.onclick = null; });

  function request(file) {
    if (!file || dialog.open || state.busy || file.session !== state.snapshot?.session_id) return;
    el('downloadName').textContent = file.name;
    el('downloadDescription').textContent = '模型 v' + file.version + ' · ' + file.label;
    const current = state.snapshot;
    confirm.onclick = () => {
      if (!dialog.open) return;
      dismiss();
      if (state.busy || current !== state.snapshot) return;
      const link = document.createElement('a');
      link.href = file.url;
      link.download = file.name;
      link.click();
    };
    dialog.showModal();
  }

  function toggle(open, restore = false) {
    options.hidden = !open;
    trigger.setAttribute('aria-expanded', String(open));
    if (open) options.querySelector('button:enabled')?.focus();
    else if (restore) trigger.focus();
  }
  trigger.onclick = () => toggle(options.hidden);
  document.addEventListener('pointerdown', event => {
    if (!options.hidden && !picker.contains(event.target)) toggle(false);
  });
  picker.addEventListener('focusout', event => {
    if (!picker.contains(event.relatedTarget)) toggle(false);
  });
  picker.addEventListener('keydown', event => {
    if (event.key === 'Escape') toggle(false, true);
    if (!['ArrowDown', 'ArrowUp'].includes(event.key)) return;
    event.preventDefault();
    if (options.hidden) return toggle(true);
    const buttons = [...options.querySelectorAll('button:enabled')];
    const delta = event.key === 'ArrowDown' ? 1 : -1;
    buttons[(buttons.indexOf(event.target) + delta + buttons.length) % buttons.length]?.focus();
  });
  for (const format of formats) {
    const button = el(format.id);
    const label = document.createElement('small');
    label.textContent = format.label;
    button.append(label);
    button.onclick = () => {
      toggle(false, true);
      request(exportFiles(state.snapshot).find(file => file.id === format.id));
    };
  }

  function update() {
    const files = exportFiles(state.snapshot);
    trigger.disabled = state.busy || !files.length;
    el('exportVersion').textContent = '导出当前模型 · v' + (state.snapshot?.version || 0);
    for (const format of formats) {
      const button = el(format.id);
      button.disabled = state.busy || !files.some(file => file.id === format.id);
      button.title = button.disabled ? '此版本暂无该格式' : format.name;
    }
    if (trigger.disabled) toggle(false);
    for (const button of document.querySelectorAll('.artifact-card[data-export]')) {
      button.disabled = state.busy;
    }
  }

  function renderCards(box, snapshot) {
    for (const file of exportFiles(snapshot)) {
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'artifact-card';
      button.dataset.export = file.key;
      button.setAttribute('aria-haspopup', 'dialog');
      button.title = '下载 v' + file.version + ' 的 ' + file.name;
      button.innerHTML = '<span><strong></strong><small></small></span><span class="artifact-dl">下载</span>';
      button.querySelector('strong').textContent = file.name;
      button.querySelector('small').textContent = file.label + ' · v' + file.version;
      button.onclick = () => request(file);
      box.append(button);
    }
    // Keep each preview tied to its original run, even after editing a new version.
    if (snapshot.artifacts?.views_4panel) {
      const show = document.createElement('button');
      show.type = 'button';
      show.className = 'view-validation';
      show.textContent = '查看四视图';
      show.setAttribute('aria-haspopup', 'dialog');
      show.onclick = () => {
        el('viewsTitle').textContent = '模型 v' + snapshot.version + ' · 四视图';
        image.src = snapshot.artifacts.views_4panel;
        preview.showModal();
      };
      box.append(show);
    }
  }
  return { update, renderCards };
}
