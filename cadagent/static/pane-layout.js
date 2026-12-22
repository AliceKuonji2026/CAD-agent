const clamp = (value, min, max) => Math.max(min, Math.min(max, value));

function readRatio(key, fallback) {
  try {
    const ratio = Number(localStorage.getItem(key));
    if (ratio > 0 && ratio < 1) return ratio;
  } catch { /* Storage can be disabled in a desktop webview. */ }
  return fallback;
}

// A right-hand pane grows when its divider moves left.
function bindDivider(id, label, resize, direction = 1) {
  const divider = document.getElementById(id);
  const vertical = divider.getAttribute('aria-orientation') === 'vertical';
  const coordinate = vertical ? 'clientX' : 'clientY';
  let start;
  let current;
  function save() {
    try {
      for (const [key, value] of Object.entries(current.preferences)) localStorage.setItem(key, String(value));
    } catch { /* Session only. */ }
  }
  divider.addEventListener('pointerdown', (event) => {
    if (!current || !event.isPrimary || event.button !== 0 || start) return;
    event.preventDefault();
    // Some webviews keep :focus-visible after pointer capture is released.
    divider.classList.add('pointer-focus');
    divider.focus({ preventScroll: true });
    divider.setPointerCapture(event.pointerId);
    start = { id: event.pointerId, position: event[coordinate], ...current };
    divider.classList.add('dragging');
  });
  divider.addEventListener('pointermove', (event) => {
    if (start?.id !== event.pointerId) return;
    resize(start.ratio + direction * (event[coordinate] - start.position) / start.total);
  });
  divider.addEventListener('lostpointercapture', (event) => {
    if (start?.id !== event.pointerId) return;
    start = null;
    divider.classList.remove('dragging');
    save();
  });
  divider.addEventListener('dblclick', () => { resize(null); save(); });
  divider.addEventListener('blur', () => divider.classList.remove('pointer-focus'));
  divider.addEventListener('keydown', (event) => {
    divider.classList.remove('pointer-focus');
    if (!current) return;
    const options = new Map([
      [vertical ? 'ArrowLeft' : 'ArrowUp', current.ratio - direction * 0.05],
      [vertical ? 'ArrowRight' : 'ArrowDown', current.ratio + direction * 0.05],
      ['Home', 0], ['End', 1], ['Enter', null],
    ]);
    if (!options.has(event.key)) return;
    event.preventDefault();
    resize(options.get(event.key));
    save();
  });
  return (preferences, total, ratio, min, max) => {
    current = { preferences, total, ratio };
    divider.setAttribute('aria-valuemin', Math.round(min * 100));
    divider.setAttribute('aria-valuemax', Math.round(max * 100));
    divider.setAttribute('aria-valuenow', Math.round(ratio * 100));
    divider.setAttribute('aria-valuetext', label + '占 ' + Math.round(ratio * 100) + '%');
  };
}

// Keep the opposite pane still while dragging, and reserve room for the 3D tools.
export function fitColumns(width, chat, sidebar, side, next) {
  const wide = sidebar !== null;
  const minChat = (wide ? 250 : 245) / width;
  const minSidebar = wide ? 235 / width : 0;
  const limit = Math.max(minChat + minSidebar, 1 - 340 / width);
  sidebar = wide ? clamp(sidebar, minSidebar, limit - minChat) : 0;
  chat = clamp(chat, minChat, limit - sidebar);
  if (side === 'chat') chat = clamp(next, minChat, limit - sidebar);
  if (side === 'sidebar' && wide) sidebar = clamp(next, minSidebar, limit - chat);
  return { chat, sidebar, minChat, minSidebar, limit };
}

export const defaultColumns = { chat: 0.215, sidebar: 0.22 };
const defaultParts = 0.41;

export function fitRows(height, requested) {
  const min = Math.min(0.25, 92 / height);
  const max = 1 - Math.min(0.48, 200 / height);
  return { min, max, ratio: clamp(requested ?? defaultParts, min, max) };
}

export function setupPaneLayout() {
  const workspace = document.querySelector('.workspace');
  const pane = document.getElementById('inspector');
  const chatDivider = document.getElementById('chatDivider');
  const sidebarDivider = document.getElementById('sidebarDivider');
  const chatInfo = bindDivider('chatDivider', '对话栏', (value) => columns('chat', value));
  const sidebarInfo = bindDivider('sidebarDivider', '右栏', (value) => columns('sidebar', value), -1);
  const {chat: defaultChat, sidebar: defaultSidebar} = defaultColumns;
  const chatKey = 'cad-agent.chatRatio.v1';
  const sidebarKey = 'cad-agent.sidebarRatio.v1';
  const compactKey = 'cad-agent.compactChatRatio.v1';
  let chat = readRatio(chatKey, defaultChat);
  let sidebar = readRatio(sidebarKey, defaultSidebar);
  let compactChat = readRatio(compactKey, 0.4);
  let available = 0;

  function columns(side, next) {
    if (!chatDivider.offsetWidth) return; // Single column.
    const wide = sidebarDivider.offsetWidth > 0;
    const width = available - chatDivider.offsetWidth - sidebarDivider.offsetWidth;
    if (width <= 0) return;
    const fallback = side === 'sidebar' ? defaultSidebar : wide ? defaultChat : 0.4;
    const fitted = fitColumns(width, wide ? chat : compactChat, wide ? sidebar : null, side, next ?? fallback);
    if (side && wide) {
      chat = fitted.chat;
      sidebar = fitted.sidebar;
    } else if (side) compactChat = fitted.chat;
    workspace.style.setProperty('--chat-width', Math.round(fitted.chat * width) + 'px');
    const preferences = wide ? { [chatKey]: chat, [sidebarKey]: sidebar } : { [compactKey]: compactChat };
    chatInfo(preferences, width, fitted.chat, fitted.minChat, fitted.limit - fitted.sidebar);
    if (wide) {
      workspace.style.setProperty('--inspector-width', Math.round(fitted.sidebar * width) + 'px');
      sidebarInfo(preferences, width, fitted.sidebar, fitted.minSidebar, fitted.limit - fitted.chat);
    }
  }
  new ResizeObserver(([entry]) => {
    available = entry.contentRect.width;
    columns();
  }).observe(workspace);

  const key = 'cad-agent.partsRatio.v1';
  const partsInfo = bindDivider('inspectorDivider', '部件表', rows);
  const divider = document.getElementById('inspectorDivider');
  let parts = readRatio(key, defaultParts);
  function rows(next) {
    const height = pane.clientHeight - divider.offsetHeight;
    if (height <= 0) return;
    const { min, max, ratio } = fitRows(height, next === undefined ? parts : next);
    if (next !== undefined) parts = ratio;
    pane.style.setProperty('--parts-height', Math.round(ratio * height) + 'px');
    partsInfo({ [key]: parts }, height, ratio, min, max);
  }
  new ResizeObserver(() => rows()).observe(pane);
}
