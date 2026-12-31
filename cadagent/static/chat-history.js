const storagePrefix = 'cad-agent.history.v1:';
const timestampFormat = new Intl.DateTimeFormat('zh-CN', { dateStyle: 'medium', timeStyle: 'short' });
const auxiliaryJsonNames = new Set(['meta.json', 'metrics.json', 'validation.json', 'params.json', 'plan.json', 'manifest.json']);

function sessionTitle(session) {
  const message = session.messages.find((item) => item.role === 'user') || session.messages[0];
  const title = (session.summary || message.text).replace(/\s+/gu, ' ').trim();
  return title.length > 60 ? `${title.slice(0, 60)}…` : title;
}

function normalizeImages(rawImages) {
  if (!Array.isArray(rawImages)) return [];
  const out = [];
  for (const img of rawImages) {
    if (!img || typeof img !== 'object') continue;
    const url = typeof img.url === 'string' && img.url.trim() ? img.url.trim() : '';
    const data_url = !url && typeof img.data_url === 'string' && img.data_url.startsWith('data:image/')
      ? img.data_url
      : '';
    const file = typeof img.file === 'string' ? img.file : '';
    const name = typeof img.name === 'string' && img.name.trim() ? img.name.trim() : (file || '参考图');
    if (url || data_url || file) {
      const entry = { name };
      if (file) entry.file = file;
      if (url) entry.url = url;
      if (data_url) entry.data_url = data_url;
      out.push(entry);
    }
  }
  return out;
}

function normalizeMessages(rawMessages) {
  if (!Array.isArray(rawMessages)) return [];
  const out = [];
  for (const message of rawMessages) {
    if (!message || (message.role !== 'user' && message.role !== 'agent')) continue;
    if (typeof message.text !== 'string' || !message.text.trim() || !Number.isFinite(message.time)) continue;
    const images = normalizeImages(message.images);
    const entry = {
      role: message.role,
      text: message.text,
      error: Boolean(message.error),
      time: message.time,
    };
    if (images.length) entry.images = images;
    out.push(entry);
  }
  return out;
}

function countSessionImages(session) {
  return (session?.messages || []).reduce((sum, msg) => sum + (Array.isArray(msg.images) ? msg.images.length : 0), 0);
}

function readSession(raw) {
  try {
    const record = JSON.parse(raw);
    if (typeof record?.id !== 'string' || !Array.isArray(record.messages)) return null;
    const messages = normalizeMessages(record.messages);
    if (!messages.length) return null;
    return {
      id: record.id,
      messages,
      part: typeof record.part === 'string' ? record.part : '',
      summary: typeof record.summary === 'string' ? record.summary : '',
      has_model: Boolean(record.has_model),
      has_images: Boolean(record.has_images || messages.some((m) => m.images?.length)),
      version_count: Number.isFinite(record.version_count) ? record.version_count : 0,
      llm_model: typeof record.llm_model === 'string' ? record.llm_model : '',
      thumbnail_url: typeof record.thumbnail_url === 'string' ? record.thumbnail_url : '',
    };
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

function importJsonlSession(text, name) {
  const messages = [];
  let runId;
  for (const line of text.split(/\r?\n/u)) {
    if (!line.trim()) continue;
    const { event, ts, payload } = JSON.parse(line);
    const time = new Date(ts).getTime();
    if (!Number.isFinite(time) || !payload) continue;
    const error = payload.status === 'failed';
    let message = payload.text;
    if (event === 'user_images' && Array.isArray(payload.images)) {
      const refs = payload.images
        .filter((item) => item && typeof item === 'object' && (item.path || item.file))
        .map((item) => {
          const rawPath = String(item.file || item.path || '');
          const file = rawPath.split(/[\\/]/u).pop() || rawPath;
          return {
            name: typeof item.name === 'string' && item.name.trim() ? item.name.trim() : file,
            file,
          };
        });
      if (refs.length) {
        for (let i = messages.length - 1; i >= 0; i--) {
          if (messages[i].role === 'user') {
            messages[i].images = refs;
            break;
          }
        }
      }
      continue;
    }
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

/**
 * Pure parser for imported chat history files.
 * Supports:
 *   - chat.json (cadagent-chat-v1 / exported backup JSON)
 *   - session.json ({ id, messages } or { session_id, messages })
 *   - conversation.jsonl
 * Safely skips auxiliary sibling JSON files (meta.json, metrics.json, etc.).
 */
export function parseImportedSessionFiles(entries) {
  const sessions = [];
  let skipped = 0;
  let unreadable = 0;
  for (const entry of entries || []) {
    const name = String(entry?.name || '');
    const lower = name.toLowerCase();
    const base = lower.split(/[\\/]/u).pop() || lower;
    const text = String(entry?.text ?? '');
    if (auxiliaryJsonNames.has(base)) {
      skipped++;
      continue;
    }
    try {
      if (base.endsWith('.json')) {
        const parsed = JSON.parse(text);
        if (parsed && typeof parsed === 'object' && Array.isArray(parsed.messages)) {
          const messages = normalizeMessages(parsed.messages);
          const id = typeof parsed.id === 'string' && parsed.id
            ? parsed.id
            : (typeof parsed.session_id === 'string' && parsed.session_id
              ? parsed.session_id
              : (messages[0] ? `import-${messages[0].time}-${base}` : ''));
          if (messages.length && id) {
            sessions.push({
              id,
              messages,
              part: typeof parsed.part === 'string' ? parsed.part : '',
              summary: typeof parsed.summary === 'string' ? parsed.summary : '',
              has_model: Boolean(parsed.has_model || (Number(parsed.version) > 0)),
              has_images: Boolean(parsed.has_images || messages.some((m) => m.images?.length)),
              version_count: Number.isFinite(parsed.version_count)
                ? parsed.version_count
                : (Number.isFinite(parsed.version) ? parsed.version : 0),
              llm_model: typeof parsed.llm_model === 'string' ? parsed.llm_model : '',
            });
            continue;
          }
        }
        unreadable++;
      } else {
        const session = importJsonlSession(text, name);
        if (session) sessions.push(session);
        else unreadable++;
      }
    } catch {
      unreadable++;
    }
  }
  return { sessions, skipped, unreadable };
}

export function setupChatHistory({ resume }) {
  const dialog = document.getElementById('historyDialog');
  const search = document.getElementById('historySearch');
  const list = document.getElementById('historyList');
  const detail = document.getElementById('historyDetail');
  const files = document.getElementById('historyFiles');
  const status = document.getElementById('historyStatus');
  const open = document.getElementById('resumeHistoryBtn');
  const refresh = document.getElementById('refreshHistoryBtn');
  const warning = document.getElementById('historySaveWarning');
  const opened = new Map();
  const unsaved = new Set();
  let selectedId;

  function mergeSessionMeta(existing, incoming) {
    return {
      ...existing,
      ...incoming,
      part: incoming.part || existing?.part || '',
      summary: incoming.summary || existing?.summary || '',
      has_model: Boolean(incoming.has_model || existing?.has_model),
      has_images: Boolean(incoming.has_images || existing?.has_images),
      version_count: Math.max(incoming.version_count || 0, existing?.version_count || 0),
      llm_model: incoming.llm_model || existing?.llm_model || '',
      thumbnail_url: incoming.thumbnail_url || existing?.thumbnail_url || '',
    };
  }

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

  function downloadBackup(session) {
    const payload = {
      schema: 'cadagent-chat-v1',
      ...session,
    };
    const blob = new Blob([JSON.stringify(payload, null, 2)], { type: 'application/json;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `${session.id}.chat.json`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
  }

  function showSession(session) {
    detail.replaceChildren();
    open.hidden = !session || !/^s_\d{8}_\d{6}_[0-9a-f]{6}$/u.test(session.id);
    if (!session) {
      detail.textContent = '选择一条会话查看完整对话。';
      return;
    }
    const header = document.createElement('div');
    header.className = 'history-session-head';
    const titleWrap = document.createElement('div');
    titleWrap.className = 'history-title-wrap';
    const title = document.createElement('h3');
    title.textContent = sessionTitle(session);
    const meta = document.createElement('span');
    const bits = [`${session.messages.length} 条消息`];
    if (session.version_count > 0) bits.push(`v${session.version_count}`);
    if (session.llm_model) bits.push(session.llm_model);
    bits.push(session.id.length > 22 ? session.id.slice(-10) : session.id);
    meta.textContent = bits.join(' · ');
    titleWrap.append(title, meta);

    const exportBtn = document.createElement('button');
    exportBtn.type = 'button';
    exportBtn.className = 'sm';
    exportBtn.textContent = '导出备份 .json';
    exportBtn.onclick = () => downloadBackup(session);
    header.append(titleWrap, exportBtn);
    detail.appendChild(header);

    if (session.thumbnail_url) {
      const thumbWrap = document.createElement('div');
      thumbWrap.className = 'history-thumb-wrap';
      const img = document.createElement('img');
      img.src = session.thumbnail_url;
      img.alt = '模型缩略图';
      img.loading = 'lazy';
      img.onerror = () => { thumbWrap.hidden = true; };
      thumbWrap.appendChild(img);
      detail.appendChild(thumbWrap);
    }

    for (const message of session.messages) {
      const bubble = document.createElement('div');
      bubble.className = `msg ${message.role}${message.error ? ' err' : ''}`;
      const author = document.createElement('strong');
      author.textContent = message.role === 'user' ? '你' : 'Agent';
      bubble.appendChild(author);
      if (message.images?.length) {
        const gallery = document.createElement('div');
        gallery.className = 'msg-images';
        for (const img of message.images) {
          const src = img.url || img.data_url;
          if (!src) continue;
          const pic = document.createElement('img');
          pic.src = src;
          pic.alt = img.name || '参考图';
          pic.title = `点击查看大图：${img.name || '参考图'}`;
          pic.loading = 'lazy';
          pic.onclick = () => {
            const preview = document.getElementById('viewsDialog');
            if (!preview) return;
            document.getElementById('viewsTitle').textContent = `参考图 · ${img.name || 'input'}`;
            preview.querySelector('img').src = src;
            preview.showModal();
          };
          gallery.appendChild(pic);
        }
        if (gallery.children.length) bubble.appendChild(gallery);
      }
      const body = document.createElement('div');
      body.textContent = message.text;
      bubble.appendChild(body);
      detail.appendChild(bubble);
    }
    detail.scrollTop = 0;
  }

  function render() {
    const query = search.value.trim().toLowerCase();
    const results = [...opened.values()]
      .map((session) => ({ session, match: session.messages.find((message) => message.text.toLowerCase().includes(query)) }))
      .filter((entry) => entry.match || (query && (entry.session.part || '').toLowerCase().includes(query)))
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
      const badges = document.createElement('div');
      badges.className = 'history-badges';
      if (session.part) {
        const partTag = document.createElement('em');
        partTag.className = 'history-badge';
        partTag.textContent = session.part;
        badges.appendChild(partTag);
      }
      if (session.has_model) {
        const modelTag = document.createElement('em');
        modelTag.className = 'history-badge ok';
        modelTag.textContent = session.version_count > 0 ? `v${session.version_count} · 3D模型` : '3D模型';
        badges.appendChild(modelTag);
      }
      if (session.has_images || session.messages.some((m) => m.images?.length)) {
        const imgTag = document.createElement('em');
        imgTag.className = 'history-badge vision';
        imgTag.textContent = '图文';
        badges.appendChild(imgTag);
      }
      const idTag = document.createElement('em');
      idTag.className = 'history-badge id';
      idTag.textContent = session.id.slice(-6);
      badges.appendChild(idTag);

      const time = document.createElement('time');
      time.textContent = timestampFormat.format(session.messages.at(-1).time);
      const snippet = document.createElement('span');
      snippet.textContent = searchPreview(query && match ? match.text : session.messages.at(-1).text, query);
      row.append(title, badges, time);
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
      let updated = 0;
      for (const item of runs) {
        const session = readSession(JSON.stringify(item));
        if (!session) continue;
        const existing = opened.get(session.id);
        if (!existing) {
          if (save(session)) imported++;
        } else if (
          session.messages.length > existing.messages.length
          || countSessionImages(session) > countSessionImages(existing)
          || session.thumbnail_url !== existing.thumbnail_url
          || session.part !== existing.part
        ) {
          save(mergeSessionMeta(existing, session));
          updated++;
        }
      }
      if (dialog.open) {
        render();
        if (!silent) {
          status.textContent = imported > 0
            ? `已同步本地 ${imported} 条新记录。`
            : (updated > 0 ? `已刷新 ${updated} 条记录信息。` : '本地记录已是最新。');
        }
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
  if (refresh) {
    refresh.onclick = () => {
      status.textContent = '正在刷新本地 runs/…';
      void syncServerRuns({ silent: false });
    };
  }
  document.getElementById('closeHistoryBtn').onclick = () => dialog.close();
  search.oninput = render;
  document.getElementById('importHistoryBtn').onclick = () => files.click();
  const importButton = document.getElementById('importHistoryBtn');
  files.onchange = async () => {
    importButton.disabled = true;
    readSaved();
    const entries = [];
    for (const file of files.files) {
      entries.push({ name: file.name, text: await file.text() });
    }
    const { sessions, skipped, unreadable } = parseImportedSessionFiles(entries);
    let imported = 0;
    let existing = 0;
    for (const session of sessions) {
      if (opened.has(session.id)) existing++;
      else if (save(session)) imported++;
    }
    files.value = '';
    importButton.disabled = false;
    const parts = [`已导入 ${imported} 个会话`];
    if (existing) parts.push(`${existing} 个已存在`);
    if (skipped) parts.push(`已跳过 ${skipped} 个辅助文件`);
    if (unreadable) parts.push(`${unreadable} 个文件无法导入`);
    if (unsaved.size) parts.push('部分记录未能保存');
    status.textContent = parts.join('，') + '。';
    render();
  };
  window.addEventListener('storage', (event) => {
    if (!dialog.open || !event.key?.startsWith(storagePrefix)) return;
    readSaved();
    render();
  });

  void syncServerRuns({ silent: true });

  const record = (id, role, text, error, images = null) => {
    if (!id || !text?.trim()) return;
    let session = opened.get(id);
    if (!session) {
      try { session = readSession(localStorage.getItem(storagePrefix + id)); } catch { /* Keep a copy in memory. */ }
    }
    session ||= { id, messages: [] };
    const normImgs = normalizeImages(images).filter((img) => img.url || img.file);
    const entry = { role, text, error, time: Date.now() };
    if (normImgs.length) entry.images = normImgs;
    session.messages.push(entry);
    if (normImgs.length) session.has_images = true;
    save(session);
    if (dialog.open) render();
  };
  record.attachImages = (id, images) => {
    if (!id) return;
    const normImgs = normalizeImages(images).filter((img) => img.url || img.file);
    if (!normImgs.length) return;
    const session = opened.get(id);
    if (!session) return;
    for (let i = session.messages.length - 1; i >= 0; i--) {
      if (session.messages[i].role === 'user') {
        session.messages[i].images = normImgs;
        session.has_images = true;
        save(session);
        if (dialog.open) render();
        break;
      }
    }
  };
  return record;
}
