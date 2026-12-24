export const themeKey = 'cadagent.theme.v1';

export function normalizeTheme(name) {
  return ['mist', 'obsidian', 'paper', 'blueprint'].includes(name) ? name : 'mist';
}

export function preferGrid(theme, preference) {
  if (preference === 'on' || preference === 'off') return preference === 'on';
  return theme === 'obsidian' || theme === 'blueprint';
}

// Read once per change, never per frame or part.
export function viewportPalette(style = getComputedStyle(document.documentElement)) {
  const get = name => style.getPropertyValue('--' + name).trim();
  return {
    major: get('grid-major'), minor: get('grid-minor'), gridOpacity: Number(get('grid-opacity')),
    edge: get('edge'), edgeOpacity: Number(get('edge-opacity')),
    clip: get('clip'), rim: get('clip-rim'), clipOpacity: Number(get('clip-opacity')),
    overlay: get('overlay'), selection: get('selection'), glow: get('selection-light'),
    ghost: get('ghost'), measure: get('measure'),
  };
}

export function setupTheme(onChange) {
  const root = document.documentElement;
  const picker = document.getElementById('themeSelect');
  const scenery = document.getElementById('scenery');
  const grid = document.getElementById('showGrid');
  const gridKey = 'cad-agent.grid.v1';
  let preference;
  try {
    preference = localStorage.getItem(gridKey);
    if (!preference) {
      const legacyGrid = JSON.parse(localStorage.getItem('cad-agent.canvasBackground.v1'))?.grid;
      if (typeof legacyGrid === 'boolean') preference = legacyGrid ? 'on' : 'off';
    }
  } catch { /* Private webviews may disable storage. */ }

  function apply(value) {
    const theme = normalizeTheme(value);
    root.dataset.theme = picker.value = theme;
    document.getElementById('themeIcon').setAttribute('href', '#ico-' + theme);
    document.getElementById('themeName').textContent = picker.selectedOptions[0].textContent;
    scenery.hidden = theme !== 'mist';
    grid.checked = preferGrid(theme, preference);
    onChange(viewportPalette(), grid.checked);
  }
  function save(key, value) {
    try { localStorage.setItem(key, value); } catch { /* Keep in-memory controls active. */ }
  }
  picker.addEventListener('change', () => {
    apply(picker.value);
    save(themeKey, picker.value);
  });
  grid.addEventListener('change', () => {
    preference = grid.checked ? 'on' : 'off';
    save(gridKey, preference);
  });
  window.addEventListener('storage', event => {
    if (event.key === themeKey) apply(event.newValue);
    if (event.key === gridKey) {
      preference = event.newValue;
      apply(picker.value);
    }
  });
  apply(root.dataset.theme);
}
