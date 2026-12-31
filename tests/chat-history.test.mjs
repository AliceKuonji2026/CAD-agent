import test from 'node:test';
import assert from 'node:assert/strict';
import { parseImportedSessionFiles } from '../cadagent/static/chat-history.js';

test('parseImportedSessionFiles supports chat.json, session.json, and conversation.jsonl while skipping auxiliary JSONs', () => {
  const chatJson = JSON.stringify({
    schema: 'cadagent-chat-v1',
    id: 's_20261227_101500_abcdef',
    part: 'bicycle',
    version: 2,
    llm_model: 'deepseek-chat',
    messages: [
      { role: 'user', text: '做一辆自行车', error: false, time: 1735265700000 },
      { role: 'agent', text: '模型已生成并通过校验（v2）。', error: false, time: 1735265760000 },
    ],
  });
  const sessionJson = JSON.stringify({
    session_id: 's_20261226_090000_123456',
    messages: [
      { role: 'user', text: '做一个垫圈', error: false, time: 1735174800000 },
    ],
  });
  const jsonl = [
    JSON.stringify({ ts: '2026-12-25T10:00:00.000', event: 'user', payload: { text: '做一个六角螺母' } }),
    JSON.stringify({ ts: '2026-12-25T10:01:00.000', event: 'agent', payload: { run_id: 's_20261225_100000_654321-v1', status: 'model_ready', text: '已完成' } }),
  ].join('\n');

  const res = parseImportedSessionFiles([
    { name: 'chat.json', text: chatJson },
    { name: 'meta.json', text: '{"part":"bicycle"}' },
    { name: 'metrics.json', text: '{"volume":123}' },
    { name: 'session.json', text: sessionJson },
    { name: 'conversation.jsonl', text: jsonl },
    { name: 'broken.json', text: '{not-json' },
  ]);

  assert.equal(res.sessions.length, 3);
  assert.equal(res.skipped, 2);
  assert.equal(res.unreadable, 1);
  assert.equal(res.sessions[0].id, 's_20261227_101500_abcdef');
  assert.equal(res.sessions[0].part, 'bicycle');
  assert.equal(res.sessions[0].has_model, true);
  assert.equal(res.sessions[1].id, 's_20261226_090000_123456');
  assert.equal(res.sessions[2].id, 's_20261225_100000_654321');
});

test('parseImportedSessionFiles preserves reference images from chat.json and conversation.jsonl user_images', () => {
  const chatJson = JSON.stringify({
    id: 's_20261231_111629_564890',
    messages: [
      {
        role: 'user',
        text: '照着这张图做个安装件',
        error: false,
        time: 1735614989000,
        images: [{ name: 'sketch.png', file: 'img_1_abc12345.png', url: '/api/history/runs/s_20261231_111629_564890/inputs/img_1_abc12345.png' }],
      },
      { role: 'agent', text: '已完成', error: false, time: 1735615000000 },
    ],
  });
  const jsonl = [
    JSON.stringify({ ts: '2026-12-31T11:16:29.000', event: 'user', payload: { text: '照着这张图做', has_images: true } }),
    JSON.stringify({ ts: '2026-12-31T11:16:29.100', event: 'user_images', payload: { images: [{ path: 'C:\\runs\\s_1\\inputs\\img_1_deadbeef.png', name: 'ref.png', sha256: 'deadbeef' }] } }),
    JSON.stringify({ ts: '2026-12-31T11:16:40.000', event: 'agent', payload: { run_id: 's_20261231_111629_111111-v1', status: 'model_ready', text: '已完成' } }),
  ].join('\n');

  const res = parseImportedSessionFiles([
    { name: 'chat.json', text: chatJson },
    { name: 'conversation.jsonl', text: jsonl },
  ]);
  assert.equal(res.sessions.length, 2);
  assert.equal(res.sessions[0].has_images, true);
  assert.equal(res.sessions[0].messages[0].images[0].url, '/api/history/runs/s_20261231_111629_564890/inputs/img_1_abc12345.png');
  assert.equal(res.sessions[1].messages[0].images[0].file, 'img_1_deadbeef.png');
  assert.equal(res.sessions[1].messages[0].images[0].name, 'ref.png');
});
