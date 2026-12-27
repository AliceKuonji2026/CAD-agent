export const themeKey = 'cadagent.theme.v1';

export function normalizeTheme(name) {
  return ['mist', 'obsidian', 'paper', 'blueprint'].includes(name) ? name : 'mist';
}

export function preferGrid(theme, preference) {
  if (preference === 'on' || preference === 'off') return preference === 'on';
  return theme === 'obsidian' || theme === 'blueprint';
}

/**
 * Pure adaptive floor grid sizing based on model bounds and camera distance.
 * Ensures the grid always feels generous even for large assemblies (e.g. bicycles)
 * or when the user zooms far out.
 */
export function computeAdaptiveGridSpec(bounds, cameraDistance = 0) {
  let maxSpan = 0;
  let centerX = 0;
  let centerY = 0;
  let floorZ = 0;
  if (bounds && bounds.min && bounds.max) {
    const sx = Math.abs(bounds.max.x - bounds.min.x);
    const sy = Math.abs(bounds.max.y - bounds.min.y);
    const sz = Math.abs(bounds.max.z - bounds.min.z);
    maxSpan = Math.max(sx, sy, sz);
    centerX = (bounds.min.x + bounds.max.x) * 0.5;
    centerY = (bounds.min.y + bounds.max.y) * 0.5;
    floorZ = Math.min(0, Number.isFinite(bounds.min.z) ? bounds.min.z : 0);
  }
  const distSpan = Number.isFinite(cameraDistance) && cameraDistance > 0 ? cameraDistance * 2.4 : 0;
  const rawSize = Math.max(800, maxSpan * 3.8, distSpan);
  const exp = Math.floor(Math.log10(rawSize));
  const pow = 10 ** Math.max(0, exp);
  const frac = rawSize / pow;
  let stepMult = 1;
  if (frac > 5) stepMult = 10;
  else if (frac > 2.5) stepMult = 5;
  else if (frac > 1.2) stepMult = 2.5;
  const size = Math.max(800, Math.round(stepMult * pow));
  const majorDivisions = 40;
  const step = size / majorDivisions;
  const axesSize = Math.max(28, Math.round(Math.max(maxSpan * 0.35, size * 0.06)));
  return {
    size,
    divisions: majorDivisions,
    step,
    centerX: Number.isFinite(centerX) ? centerX : 0,
    centerY: Number.isFinite(centerY) ? centerY : 0,
    floorZ: Number.isFinite(floorZ) ? floorZ : 0,
    axesSize,
  };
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

export function setupTheme(onChange, { onPersist } = {}) {
  const root = document.documentElement;
  const picker = document.getElementById('themeSelect');
  const scenery = document.getElementById('scenery');
  const grid = document.getElementById('showGrid');
  const gridKey = 'cad-agent.grid.v1';
  let preference = 'auto';
  try {
    const stored = localStorage.getItem(gridKey);
    if (stored === 'on' || stored === 'off' || stored === 'auto') {
      preference = stored;
    } else {
      const legacyGrid = JSON.parse(localStorage.getItem('cad-agent.canvasBackground.v1'))?.grid;
      if (typeof legacyGrid === 'boolean') preference = legacyGrid ? 'on' : 'off';
    }
  } catch { /* Private webviews may disable storage. */ }

  function save(key, value) {
    try { localStorage.setItem(key, value); } catch { /* Keep in-memory controls active. */ }
  }
  function emitPersist(partial) {
    if (typeof onPersist === 'function') onPersist(partial);
  }
  function apply(value, gridPref = preference) {
    const theme = normalizeTheme(value);
    preference = (gridPref === 'on' || gridPref === 'off' || gridPref === 'auto') ? gridPref : 'auto';
    root.dataset.theme = picker.value = theme;
    document.getElementById('themeIcon').setAttribute('href', '#ico-' + theme);
    document.getElementById('themeName').textContent = picker.selectedOptions[0].textContent;
    scenery.hidden = theme !== 'mist';
    grid.checked = preferGrid(theme, preference);
    onChange(viewportPalette(), grid.checked);
  }
  picker.addEventListener('change', () => {
    apply(picker.value, preference);
    save(themeKey, picker.value);
    emitPersist({ theme: normalizeTheme(picker.value) });
  });
  grid.addEventListener('change', () => {
    preference = grid.checked ? 'on' : 'off';
    save(gridKey, preference);
    onChange(viewportPalette(), grid.checked);
    emitPersist({ grid: preference });
  });
  window.addEventListener('storage', event => {
    if (event.key === themeKey) apply(event.newValue, preference);
    if (event.key === gridKey) {
      apply(picker.value, event.newValue || 'auto');
    }
  });
  apply(root.dataset.theme, preference);

  return {
    applyPreferences(prefs = {}, { persistLocal = true } = {}) {
      const nextTheme = prefs.theme !== undefined ? normalizeTheme(prefs.theme) : normalizeTheme(picker.value);
      const nextGrid = (prefs.grid === 'on' || prefs.grid === 'off' || prefs.grid === 'auto') ? prefs.grid : preference;
      apply(nextTheme, nextGrid);
      if (persistLocal) {
        save(themeKey, nextTheme);
        save(gridKey, nextGrid);
      }
    },
    getPreferences() {
      return {
        theme: normalizeTheme(picker.value),
        grid: preference,
      };
    },
  };
}
