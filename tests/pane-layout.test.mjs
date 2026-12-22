import test from 'node:test';
import assert from 'node:assert/strict';
import { defaultColumns, fitColumns, fitRows } from '../cadagent/static/pane-layout.js';

test('dragging either divider keeps the opposite pane still and leaves room for the model', () => {
  for (const width of [974, 1464, 2000]) {
    const original = fitColumns(width, 0.4, 0.35);
    const left = fitColumns(width, 0.4, 0.35, 'chat', 1);
    const right = fitColumns(width, 0.4, 0.35, 'sidebar', 1);
    assert.equal(left.sidebar, original.sidebar);
    assert.equal(right.chat, original.chat);
    for (const layout of [left, right]) {
      assert.equal(Math.round(width * (1 - layout.chat - layout.sidebar)), 340);
    }
    assert.equal(Math.round(width * fitColumns(width, 0.4, 0.35, 'sidebar', 0).sidebar), 235);
    assert.equal(Math.round(width * fitColumns(width, 0.4, 0.35, 'chat', 0).chat), 250);
  }
});

test('when the inspector wraps onto its own row it takes no width from the viewport', () => {
  const result = fitColumns(607, 0.4, null, 'chat', 1);
  assert.equal(result.sidebar, 0);
  assert.equal(Math.round(result.chat * 607), 267);
});

test('desktop defaults reserve at least 55% for the viewport and protect the parameter editor', () => {
  for (const width of [1100, 1280, 1512, 1920]) {
    const {chat, sidebar} = fitColumns(width - 2, defaultColumns.chat, defaultColumns.sidebar);
    assert.ok((width - 2) * (1 - chat - sidebar) >= width * .55);
  }
  assert.equal(fitRows(800, null).ratio, .41);
  assert.equal(fitRows(800, 1).ratio, .75);
  assert.equal(fitRows(800, 0).ratio, 92 / 800);
  assert.equal(fitRows(360, 1).ratio, .52);
});
