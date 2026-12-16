// Version metadata is read-only. Switching A/B never changes the running session.
export function parameterChanges(before, after, specs = []) {
  if (!before || !after || !Object.keys(before).length || !Object.keys(after).length) return [];
  const labels = new Map(specs.map(spec => [spec.key, spec]));
  const changes = [];
  const value = n => Number.isFinite(n) ? String(n) : '—';
  for (const key of new Set([...Object.keys(before), ...Object.keys(after)])) {
    if (before[key] === after[key]) continue;
    const {label, unit} = labels.get(key) || {};
    changes.push(`${label || key} ${value(before[key])} → ${value(after[key])}${unit ? ' ' + unit : ''}`);
  }
  return changes;
}

export function versionChoices(snap) {
  // An older server supplies just the previous and current previews.
  const items = snap.versions ?? [
    {version: snap.prev_version, model_url: snap.prev_model_url},
    {version: snap.version, model_url: snap.model_url},
  ];
  const versions = items.filter(item => item.version > 0 && item.model_url)
    .sort((a, b) => a.version - b.version);
  return versions.map((item, i) => {
    const previous = item.parent_version
      ? versions.find(entry => entry.version === item.parent_version) : versions[i - 1];
    const branched = item.parent_version && item.parent_version !== versions[i - 1]?.version;
    const changes = parameterChanges(previous?.params, item.params, snap.param_specs);
    let description = item.version === 1 ? '初始模型' : item.summary?.slice(0, 36);
    if (changes.length) description = changes[0] + (changes.length > 1 ? ` 等 ${changes.length} 项` : '');
    const origin = branched ? `（基于 v${item.parent_version}）` : '';
    const label = `v${item.version}${origin}` + (description ? ` · ${description}` : '');
    return {...item, label};
  });
}

// Selecting the other side's version is equivalent to swapping the two sides.
export function selectVersion(pair, side, version) {
  if (pair[1 - side] === version) return [pair[1], pair[0]];
  return pair.map((entry, i) => i === side ? version : entry);
}

export function setupVersionComparison(main, createView, refreshExplosion, editVersion) {
  const el = id => document.getElementById(id);
  const button = el('compareBtn');
  const tools = el('compareTools');
  const status = el('comparisonStatus');
  const editButtons = [el('editLeftVersion'), el('editRightVersion')];
  const editNote = el('editVersionNote');
  const returnButton = el('returnToLatest');
  let current = 0;
  const selects = [el('compareLeft'), el('compareRight')];
  const modes = tools.querySelectorAll('[data-comparison]');
  const opacity = el('overlayOpacity');
  let choices = [], pair = [], specs = [];
  let left, right;
  let overlay = false;
  let request = 0;

  function views() {
    return tools.hidden ? [main] : overlay ? [right] : [right, left];
  }

  function toggle(active) {
    tools.hidden = !active;
    editNote.hidden = active || !choices.some(item => item.editable && item.version > current);
    main.container.hidden = active;
    right.container.hidden = !active;
    button.classList.toggle('active', active);
    button.setAttribute('aria-pressed', String(active));
    el('compareLabel').textContent = active ? '退出对比' : '版本对比';
    button.title = active ? '返回当前模型' : '选择同一会话中的两个版本';
    el('measureBtn').disabled = active;
    el('measureBtn').title = active ? '退出对比后可测量当前模型' : '两点测距';
  }

  function close() {
    if (tools.hidden) return;
    ++request;
    status.textContent = '';
    toggle(false);
    left.peer = right.peer = null;
    left.container.classList.remove('visible');
    left.loadUrl(null);
    right.loadOverlay(null);
    right.loadUrl(null);
    main.resize();
    refreshExplosion();
  }

  async function display() {
    const ticket = ++request;
    const direction = right.loadedUrl
      ? right.camera.position.clone().sub(right.controls.target).normalize() : null;
    const [a, b] = pair;
    for (const [i, select] of selects.entries()) {
      select.value = String(pair[i].version);
      select.title = pair[i].label;
      const edit = editButtons[i];
      const item = pair[i];
      edit.hidden = !item.editable || item.version === current;
      edit.disabled = true;
      edit.textContent = `从 v${item.version} 继续编辑`;
      edit.onclick = () => editVersion(item.version);
    }
    el('editVersionActions').hidden = editButtons.every(edit => edit.hidden);
    for (const mode of modes) {
      const selected = (mode.dataset.comparison === 'overlay') === overlay;
      mode.classList.toggle('active', selected);
      mode.setAttribute('aria-pressed', String(selected));
    }
    el('overlayOpacityLabel').hidden = !overlay;
    el('prevLabel').textContent = `A · v${a.version}`;
    el('comparisonLabel').textContent = overlay
      ? `灰色 A · v${a.version}　实色 B · v${b.version}` : `B · v${b.version}`;
    const changes = parameterChanges(a.params, b.params, specs);
    const details = el('comparisonChanges');
    details.hidden = !changes.length;
    if (!changes.length) details.open = false;
    details.querySelector('summary').textContent = `v${a.version} → v${b.version} · ${changes.length} 项参数变化`;
    details.querySelector('ul').replaceChildren(...changes.map(text => {
      const row = document.createElement('li');
      row.textContent = text;
      return row;
    }));

    left.peer = right.peer = null;
    left.container.classList.toggle('visible', !overlay);
    left.explodeMode = right.explodeMode;
    left.explodeFactor = right.explodeFactor;
    status.textContent = '正在载入模型…';
    for (const view of views()) {
      view.container.classList.add('comparison-pending');
      view.resize();
    }
    try {
      await Promise.all([
        left.loadUrl(overlay ? null : a.model_url),
        right.loadUrl(b.model_url),
        right.loadOverlay(overlay ? a.model_url : null),
      ]);
      if (ticket !== request) return;
      if (!overlay) {
        left.peer = right;
        right.peer = left;
      }
      for (const view of views()) {
        view.setView('iso', direction);
        view.container.classList.remove('comparison-pending');
      }
      status.textContent = '';
      for (const edit of editButtons) edit.disabled = false;
      refreshExplosion();
    } catch {
      if (ticket === request) status.textContent = '预览载入失败，请重选版本或退出对比。';
    }
  }

  button.onclick = () => {
    if (!tools.hidden) return close();
    left ??= createView(el('prevBox'));
    right ??= createView(el('comparisonBox'));
    for (const view of [left, right]) {
      view.grid.visible = main.grid.visible;
      view.explodeMode = main.explodeMode;
      view.explodeFactor = main.explodeFactor;
      view.setClip(main.clip);
    }
    overlay = false;
    el('comparisonChanges').open = false;
    pair = choices.slice(-2);
    toggle(true);
    display();
    const viewport = tools.closest('.viewport-pane');
    if (viewport.getBoundingClientRect().top > window.innerHeight / 3) {
      viewport.scrollIntoView({block: 'start'});
    }
  };
  el('closeComparison').onclick = close;
  selects.forEach((select, side) => {
    select.onchange = () => {
      pair = selectVersion(pair, side, choices[select.selectedIndex]);
      display();
    };
  });
  el('swapVersions').onclick = () => {
    pair.reverse();
    display();
  };
  for (const mode of modes) {
    mode.onclick = () => {
      const next = mode.dataset.comparison === 'overlay';
      if (next === overlay) return;
      overlay = next;
      display();
    };
  }
  opacity.oninput = () => {
    right.setOverlayOpacity(Number(opacity.value) / 100);
    el('overlayOpacityValue').value = opacity.value + '%';
  };

  return {
    views,
    allViews: () => [main, left, right].filter(Boolean),
    setBusy(busy) {
      if (busy) close();
      returnButton.disabled = busy;
      button.disabled = busy || choices.length < 2;
    },
    setSnapshot(snap, busy) {
      close();
      choices = versionChoices(snap);
      current = snap.version;
      const latest = [...choices].reverse().find(item => item.editable);
      editNote.hidden = !latest || latest.version <= current;
      if (!editNote.hidden) {
        el('editVersionText').textContent = `正在编辑 v${current}，修改后将另存为新版本`;
        returnButton.textContent = `回到 v${latest.version}`;
        returnButton.onclick = () => editVersion(latest.version);
      }
      specs = snap.param_specs;
      for (const select of selects) {
        select.replaceChildren(...choices.map(item => new Option(item.label, String(item.version))));
      }
      el('comparisonTarget').textContent = `编辑与导出 · v${snap.version}`;
      button.title = choices.length < 2 ? '至少需要两个可预览版本' : '选择同一会话中的两个版本';
      button.disabled = busy || choices.length < 2;
    },
  };
}
