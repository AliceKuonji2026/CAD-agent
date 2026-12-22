// Always filter the selected part's parameters. Draft validation, in contrast,
// covers the complete model, including hidden fields and folded groups.
export function parameterMatches(spec, query) {
  const fields = [spec.group, spec.label, spec.key].join(' ').normalize('NFKC').toLowerCase();
  return query.normalize('NFKC').trim().toLowerCase().split(/\s+/u).every(term => fields.includes(term));
}

export function validParameterValue(spec, raw) {
  const value = Number(raw);
  return raw != null && String(raw).trim() !== '' && Number.isFinite(value)
    && value >= spec.min && value <= spec.max && (spec.unit !== '个' || Number.isInteger(value));
}

export function invalidParameter(specs, drafts) {
  return specs.find(spec => drafts.has(spec.key) && !validParameterValue(spec, drafts.get(spec.key)));
}

export function setupParamPanel({ list, search, count, scroll }) {
  const groups = new Map();
  const collapsed = new Set();
  const empty = document.createElement('div');
  empty.className = 'param-empty';
  empty.setAttribute('role', 'status');
  let previousScope;

  function filter() {
    const query = search.value.trim();
    let visible = 0;
    let total = 0;
    for (const [name, { section, entries }] of groups) {
      let matches = 0;
      for (const [spec, row] of entries) {
        row.hidden = !parameterMatches(spec, query);
        if (!row.hidden) matches++;
      }
      section.hidden = !matches;
      // Reveal matches without changing the user's fold preferences.
      section.open = Boolean(query) || !collapsed.has(name);
      visible += matches;
      total += entries.length;
    }
    if (!total) return;
    count.textContent = query ? `${visible}/${total} 项` : `${total} 项`;
    empty.hidden = visible > 0;
  }

  search.addEventListener('input', () => {
    filter();
    scroll.scrollTop = 0;
  });

  return function render(specs, scope, makeRow, emptyText) {
    if (scope !== previousScope) {
      search.value = '';
      collapsed.clear();
      previousScope = scope;
      scroll.scrollTop = 0;
    }
    search.closest('label').hidden = !specs.length;
    list.replaceChildren();
    groups.clear();
    for (const spec of specs) {
      if (!groups.has(spec.group)) {
        const section = document.createElement('details');
        section.className = 'param-group';
        const heading = document.createElement('summary');
        heading.textContent = spec.group;
        section.append(heading);
        section.addEventListener('toggle', () => {
          if (!section.isConnected || search.value.trim()) return;
          if (section.open) collapsed.delete(spec.group);
          else collapsed.add(spec.group);
        });
        groups.set(spec.group, { section, entries: [] });
        list.append(section);
      }
      const { section, entries } = groups.get(spec.group);
      const row = makeRow(spec);
      entries.push([spec, row]);
      section.append(row);
    }
    count.textContent = '';
    empty.hidden = false;
    empty.textContent = specs.length ? '未找到匹配的参数，请换个关键词。' : emptyText;
    list.append(empty);
    filter();
  };
}
