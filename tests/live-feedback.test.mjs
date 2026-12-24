import test from 'node:test';
import assert from 'node:assert/strict';
import {
  trackRunSteps, describeSteps, showSource, moduleColors, moduleError, addFeedback,
} from '../cadagent/static/live-feedback.js';

test('one run survives the rolling 50-step snapshot, repeated polls and local step resets', () => {
  const history = Array.from({ length: 50 }, (_, i) => ({ step: i + 1, ts: i, action: 'write_file' }));
  const update = trackRunSteps(history);
  const current = Array.from({ length: 65 }, (_, i) => ({ step: i % 10 + 1, ts: 50 + i, action: 'write_file' }));
  assert.equal(update(history).length, 0);
  const partial = history.slice(20).concat(current.slice(0, 20));
  assert.deepEqual(update(partial), current.slice(0, 20));
  assert.equal(update(structuredClone(partial)).length, 20);
  assert.deepEqual(update(current.slice(-50)), current);
  assert.deepEqual(update(), current);
});

test('step totals separate writes and notebook runs, distinguishing zero from missing timings', () => {
  const summary = describeSteps([
    { action: 'write_file', latency_ms: 0 },
    { action: 'write_file', latency_ms: 30 },
    { action: 'run_notebook', latency_ms: 610, ok: false },
    { action: 'run_notebook', latency_ms: 400 },
    { action: 'verify_gate' },
  ]);
  assert.match(summary.heading, /5 步 · 累计 1.04 s · 1 步失败/);
  assert.match(summary.batches, /写入 ×2 +30 ms/);
  assert.match(summary.batches, /运行 ×2 +1.01 s/);
  assert.equal(describeSteps([{ action: 'plan' }]).heading, '1 步');
  assert.equal(describeSteps([{ action: 'plan', latency_ms: 0 }]).heading, '1 步 · 累计 0 ms');
});

test('line numbers leave source text and HTML-like literals intact, including same-sized edits', () => {
  const pre = { dataset: {}, hasAttribute: () => true };
  const code = 'v = "<script>"\r\n\r\nprint(v)\n';
  showSource(pre, code);
  assert.equal(pre.textContent, code);
  assert.equal(pre.dataset.lines, '1\n2\n3\n4');
  assert.equal(pre.innerHTML, undefined);
  showSource(pre, code.replace('v', 'x'));
  assert.equal(pre.textContent[0], 'x');
  showSource(pre, 'pass');
  assert.equal(pre.dataset.lines, '1');
});

test('module colors use the manifest basename, de-duplicate swatches, and support legacy ids', () => {
  const parts = [
    { entry: 'cap.py', id: 'button', color: [0, .5, 1] },
    { entry: 'cap.py', id: 'button2', color: [0, .5, 1] },
    { entry: 'cap.py', id: 'button3', color: [1, 0, 0] },
    { entry: 'cap.py', id: 'button4', color: [-1, 0, 0] },
    { entry: 'cap.py', id: 'button5', color: 999 },
    { id: 'frame', color: [0, 0, 0] },
  ];
  assert.deepEqual(moduleColors({ path: 'parts/cap.py' }, parts), ['rgb(0, 128, 255)', 'rgb(255, 0, 0)']);
  assert.deepEqual(moduleColors({ path: 'frame.py' }, parts), ['rgb(0, 0, 0)']);
  assert.deepEqual(moduleColors({ path: 'other.py' }, parts), []);
});

test('module error shows only the matching failing file, with a compact traceback tail', () => {
  const file = { status: 'failed', path: 'x.py', error: 'line 1' };
  const event = {
    action: 'run_notebook', ok: false, detail: 'x.py -> None rc=1',
    stderr: 'line 1\nline 2\nline 3\nValueError: <input>',
  };
  const trace = [event, { ...event, detail: 'xx.py -> None rc=1', stderr: 'unrelated' }];
  assert.equal(moduleError(file, trace), 'line 2\nline 3\nValueError: <input>');
  assert.equal(moduleError(file, []), 'line 1');
  assert.equal(moduleError({ ...file, error: 'newer' }, trace), 'newer');
  assert.equal(moduleError({ ...file, status: 'passed' }, trace), '');
});

test('a shortcut appends to the draft, stays editable, and never submits it', () => {
  const input = {
    value: '底板改到 18 mm',
    focus() { this.focused = true; },
    setSelectionRange(start, end) { this.caret = [start, end]; },
  };
  addFeedback(input, '保留外观比例');
  assert.equal(input.value, '底板改到 18 mm\n保留外观比例');
  assert.equal(input.focused, true);
  assert.deepEqual(input.caret, [input.value.length, input.value.length]);
});
