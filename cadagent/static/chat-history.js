const storagePrefix = 'cad-agent.history.v1:';
const timestampFormat = new Intl.DateTimeFormat('zh-CN', { dateStyle: 'medium', timeStyle: 'short' });

function sessionTitle(session) {
  const message = session.messages.find((item) => item.role === 'user') || session.messages[0];
  const title = message.text.replace(/\s+/gu, ' ').trim();
  return title.length > 60 ? `${title.slice(0, 60)}…` : title;
}

function readSession(raw) {
  try {
    const record = JSON.parse(raw);
    if (typeof record?.id !== 'string' || !Array.isArray(record.messages)) return null;
    const messages = record.messages.filter((message) => message &&
      (message.role === 'user' || message.role === 'agent') &&
      typeof message.text === 'string' && message.text.trim() && Number.isFinite(message.time));
    return messages.length ? { id: record.id, messages } : null;
  } catch {
    return null;
  }
}

function searchPreview(text, query) {
  const line = text.replace(/\s+/gu, ' ').trim();
  const match = query ? line.toLowerCase().indexOf(query) : 0;
  const start = Math.max(0, match - 20);
  const end = start + 74;
  return `${start ? '…' : ''}${line.slice(start, end)}${line.length > end ? '…' : ''}`;
}

function importSession(text, name) {
  const messages = [];
  let runId;
  for (const line of text.split(/\r?\n/u)) {
    if (!line.trim()) continue;
    const { event, ts, payload } = JSON.parse(line);
    const time = new Date(ts).getTime();
    if (!Number.isFinite(time) || !payload) continue;
    const error = payload.status === 'failed';
    let message = payload.text;
    if (event === 'modify' && payload.patch && typeof payload.patch === 'object') {
      const changes = Object.entries(payload.patch).filter(([, value]) => Number.isFinite(value));
      if (changes.length) messages.push({ role: 'user', time, text: `调整参数 ${changes.map(([key, value]) => `${key}=${value}`).join('、')}` });
      continue;
    }
    if ((event !== 'user' && event !== 'agent') || typeof message !== 'string' || !message.trim()) continue;
    if (event === 'agent') {
      if (typeof payload.run_id === 'string') runId = payload.run_id.replace(/-v\d+$/u, '');
      message = message.replace(/\s*STEP:\s+[^\n]*?model\.step；截图:\s+[^\n]*?viewport\.png/u, '');
      const questions = Array.isArray(payload.questions)
        ? payload.questions.map((question) => question?.text || question?.prompt).filter((q) => typeof q === 'string') : [];
      if (questions.length) message += `\n${questions.map((question) => `• ${question}`).join('\n')}`;
    }
    const previous = messages.at(-1);
    if (previous?.role === event && previous.text === message) continue;
    messages.push({ role: event, text: message, error, time });
  }
  if (!messages.length) return null;
  return { id: runId || `import-${messages[0].time}-${name}`, messages };
}

export function setupChatHistory({ resume }) {
  const dialog = document.getElementById('historyDialog');
  const search = document.getElementById('historySearch');
  const list = document.getElementById('historyList');
  const detail = document.getElementById('historyDetail');
  const files = document.getElementById('historyFiles');
  const status = document.getElementById('historyStatus');
  const open = document.getElementById('resumeHistoryBtn');
  const warning = document.getElementById('historySaveWarning');
  const opened = new Map();
  const unsaved = new Set();
  let selectedId;

  function save(session) {
    opened.set(session.id, session);
    try {
      localStorage.setItem(storagePrefix + session.id, JSON.stringify(session));
      unsaved.delete(session.id);
    } catch {
      unsaved.add(session.id);
    }
    warning.hidden = !unsaved.size;
    return !unsaved.has(session.id);
  }

  function readSaved() {
    try {
      for (let i = 0; i < localStorage.length; i++) {
        const key = localStorage.key(i);
        if (!key?.startsWith(storagePrefix)) continue;
        const session = readSession(localStorage.getItem(key));
        if (session && !unsaved.has(session.id)) opened.set(session.id, session);
      }
    } catch {
      status.textContent = '当前浏览器无法读取已保存的记录。';
    }
  }

  function showSession(session) {
    detail.replaceChildren();
    open.hidden = !session || !/^s_\d{8}_\d{6}_[0-9a-f]{6}$/u.test(session.id);
    if (!session) {
      detail.textContent = '选择一条会话查看完整对话。';
      return;
    }
    const title = document.createElement('h3');
    title.textContent = sessionTitle(session);
    const header = document.createElement('div');
    header.className = 'history-session-head';
    const meta = document.createElement('span');
    meta.textContent = '对话预览 · ' + session.messages.length + ' 条消息';
    header.append(title, meta);
    detail.appendChild(header);
    for (const message of session.messages) {
      const bubble = document.createElement('div');
      bubble.className = `msg ${message.role}${message.error ? ' err' : ''}`;
      const author = document.createElement('strong');
      author.textContent = message.role === 'user' ? '你' : 'Agent';
      const body = document.createElement('div');
      body.textContent = message.text;
      bubble.append(author, body);
      detail.appendChild(bubble);
    }
    detail.scrollTop = 0;
  }

  function render() {
    const query = search.value.trim().toLowerCase();
    const results = [...opened.values()]
      .map((session) => ({ session, match: session.messages.find((message) => message.text.toLowerCase().includes(query)) }))
      .filter((entry) => entry.match)
      .sort((a, b) => b.session.messages.at(-1).time - a.session.messages.at(-1).time);
    list.replaceChildren();
    if (!results.length) {
      list.textContent = query ? '没有找到匹配的聊天记录。' : '还没有聊天记录。';
      showSession(null);
      return;
    }
    const selected = results.find((entry) => entry.session.id === selectedId) || results[0];
    selectedId = selected.session.id;
    for (const { session, match } of results) {
      const row = document.createElement('button');
      row.className = 'history-result';
      row.setAttribute('aria-pressed', String(session.id === selectedId));
      const title = document.createElement('strong');
      title.textContent = sessionTitle(session);
      const time = document.createElement('time');
      time.textContent = timestampFormat.format(session.messages.at(-1).time);
      const snippet = document.createElement('span');
      snippet.textContent = searchPreview(query ? match.text : session.messages.at(-1).text, query);
      row.append(title, time);
      if (snippet.textContent !== title.textContent) row.appendChild(snippet);
      row.onclick = () => {
        selectedId = session.id;
        for (const button of list.querySelectorAll('.history-result')) button.setAttribute('aria-pressed', String(button === row));
        showSession(session);
      };
      list.appendChild(row);
    }
    showSession(selected.session);
  }

  async function syncServerRuns({ silent = true } = {}) {
    try {
      const res = await fetch('/api/history/runs', { cache: 'no-store' });
      if (!res.ok) return;
      const data = await res.json();
      const runs = Array.isArray(data?.runs) ? data.runs : [];
      readSaved();
      let imported = 0;
      for (const item of runs) {
        const session = readSession(JSON.stringify({ id: item?.id, messages: item?.messages }));
        if (!session) continue;
        const existing = opened.get(session.id);
        if (!existing || session.messages.length > existing.messages.length) {
          if (save(session) && !existing) imported++;
        }
      }
      if (dialog.open) {
        render();
        if (!silent && imported > 0) status.textContent = `已自动同步本地 ${imported} 条历史记录。`;
      }
    } catch {
      if (!silent && dialog.open) status.textContent = '无法连接本地历史记录接口，仅显示浏览器记录。';
    }
  }

  open.onclick = async () => {
    const session = opened.get(selectedId);
    if (open.hidden || open.disabled || !session) return;
    open.disabled = true;
    status.textContent = '正在打开旧会话…';
    try {
      await resume(session);
      dialog.close();
      document.getElementById('chatInput').focus();
    } catch (error) {
      status.textContent = error.message;
    } finally {
      open.disabled = false;
    }
  };
  document.getElementById('openHistoryBtn').onclick = () => {
    status.textContent = '';
    readSaved();
    render();
    dialog.showModal();
    search.focus();
    void syncServerRuns({ silent: false });
  };
  document.getElementById('closeHistoryBtn').onclick = () => dialog.close();
  search.oninput = render;
  document.getElementById('importHistoryBtn').onclick = () => files.click();
  const importButton = document.getElementById('importHistoryBtn');
  files.onchange = async () => {
    importButton.disabled = true;
    readSaved();
    let imported = 0;
    let existing = 0;
    let unreadable = 0;
    for (const file of files.files) {
      try {
        const session = importSession(await file.text(), file.name);
        if (!session) unreadable++;
        else if (opened.has(session.id)) existing++;
        else if (save(session)) imported++;
      } catch {
        unreadable++;
      }
    }
    files.value = '';
    importButton.disabled = false;
    status.textContent = `已导入 ${imported} 个会话${existing ? `，${existing} 个已存在` : ''}${unreadable ? `，${unreadable} 个文件无法导入` : ''}${unsaved.size ? '，部分记录未能保存' : ''}。`;
    render();
  };
  window.addEventListener('storage', (event) => {
    if (!dialog.open || !event.key?.startsWith(storagePrefix)) return;
    readSaved();
    render();
  });

  void syncServerRuns({ silent: true });

  return (id, role, text, error) => {
    if (!id || !text?.trim()) return;
    let session = opened.get(id);
    if (!session) {
      try { session = readSession(localStorage.getItem(storagePrefix + id)); } catch { /* Keep a copy in memory. */ }
    }
    session ||= { id, messages: [] };
    session.messages.push({ role, text, error, time: Date.now() });
    save(session);
    if (dialog.open) render();
  };
}
