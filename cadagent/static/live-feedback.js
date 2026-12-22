// Both progress and completed snapshots send the latest 50 events. A slice
// at the previous length loses every new step once a session hits that limit.
export function trackRunSteps(previous = []) {
  let windowKeys = previous.map(stepKey);
  const collected = [];
  return (trace) => {
    if (!trace?.length) return collected;
    const keys = trace.map(stepKey);
    let overlap = Math.min(windowKeys.length, keys.length);
    while (overlap && !windowKeys.slice(-overlap).every((key, i) => key === keys[i])) overlap--;
    collected.push(...trace.slice(overlap));
    windowKeys = keys;
    return collected;
  };
}

function stepKey({ ts, step, version, action, detail, ok, latency_ms }) {
  return JSON.stringify([ts, step, version, action, detail, ok, latency_ms]);
}

function duration(ms) {
  return ms < 1000 ? Math.round(ms) + ' ms' : (ms / 1000).toFixed(2) + ' s';
}

export function describeSteps(steps) {
  const failures = steps.filter(step => step.ok === false).length;
  const times = list => {
    const measured = list.filter(t => Number.isFinite(t.latency_ms) && t.latency_ms >= 0);
    return measured.length ? duration(measured.reduce((n, t) => n + t.latency_ms, 0)) : '';
  };
  const total = times(steps);
  const heading = [steps.length + ' 步', total && '累计 ' + total, failures && failures + ' 步失败'];
  const batches = [];
  for (const [action, label] of [['write_file', '写入'], ['run_notebook', '运行']]) {
    const matching = steps.filter(t => t.action === action);
    if (matching.length > 1) batches.push((label + ' ×' + matching.length + '  ' + times(matching)).trim());
  }
  return { heading: heading.filter(Boolean).join(' · '), batches: batches.join('  /  ') };
}

// Render the gutter with CSS so selecting and copying code excludes line numbers.
export function showSource(pre, text) {
  if (pre.textContent === text && pre.hasAttribute('data-lines')) return;
  pre.textContent = text;
  const count = text.split(/\r\n?|\n/).length;
  pre.dataset.lines = Array.from({ length: count }, (_, i) => i + 1).join('\n');
}

export function moduleColors(file, parts) {
  const name = file.path.split('/').pop();
  const stem = name.replace(/\.py$/, '');
  const colors = new Set();
  for (const part of parts) {
    // The preview manifest uses entry = Path(entry_path).name, while older
    // servers only provide the component id. Prefer the explicit file match.
    const matches = part.entry === file.path || part.entry === name;
    if (!matches && part.id !== stem) continue;
    if (!Array.isArray(part.color)) continue;
    const rgb = part.color.slice(0, 3);
    if (rgb.length === 3 && rgb.every(n => Number.isFinite(n) && n >= 0 && n <= 1)) {
      colors.add('rgb(' + rgb.map(n => Math.round(n * 255)).join(', ') + ')');
      if (colors.size === 3) break;
    }
  }
  return [...colors];
}

export function moduleError(file, trace) {
  if (file.status !== 'failed') return '';
  const event = [...trace].reverse().find(t =>
    t.action === 'run_notebook' && t.ok === false && (t.detail || '').split(' -> ')[0] === file.path);
  // The file error is newer than the trace when the run has only just
  // returned. Use the longer traceback only if it describes this failure.
  const latest = file.stderr || file.error || '';
  const output = event?.stderr?.startsWith(latest) ? event.stderr : latest;
  return output.trim().split(/\r?\n/).filter(line => line.trim()).slice(-3).join('\n').slice(-320)
    || '运行失败，详情见「轨迹」。';
}

export function addFeedback(input, message) {
  const prefix = input.value.trimEnd();
  input.value = prefix ? prefix + '\n' + message : message;
  input.focus();
  input.setSelectionRange(input.value.length, input.value.length);
  input.scrollTop = input.scrollHeight;
}

export function setupQuickFeedback(input) {
  const bar = document.createElement('div');
  bar.className = 'steer-shortcuts';
  bar.hidden = true;
  for (const message of ['保留外观比例', '加厚壁厚']) {
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.textContent = '＋ ' + message;
    btn.title = '追加到输入框';
    btn.onclick = () => addFeedback(input, message);
    bar.append(btn);
  }
  input.closest('.chat-input-row').before(bar);
  return bar;
}
