export const TYPES = {
  source: { label: 'Workbook source', category: 'Sources', color: 'blue', symbol: 'file' },
  excel_table: { label: 'Import workbook data', category: 'Processing', color: 'teal', symbol: 'table' },
  dbt_table: { label: 'Transform with SQL', category: 'Processing', color: 'purple', symbol: 'code' },
  excel_report: { label: 'Build Excel report', category: 'Reports', color: 'orange', symbol: 'report' },
};

export function isNetworkSource(node) {
  if (node.type !== 'source' || typeof node.settings?.path !== 'string') return false;
  const path = node.settings.path.replaceAll('\\', '/');
  if (/^\/\/\?\/UNC\//i.test(path)) return /^\/\/\?\/UNC\/[^/]+\/[^/]+/i.test(path);
  if (path.startsWith('//?/') || path.startsWith('//./')) return false;
  return /^\/\/[^/]+\/[^/]+/.test(path);
}

export function nodesFor(config) {
  return [
    ...Object.entries(config.sources || {}).map(([name, settings]) => ({ id: `source:${name}`, name, type: 'source', settings })),
    ...Object.entries(config.steps).map(([name, settings]) => ({ id: name, name, type: settings.type, settings })),
  ];
}

export function edgesFor(config) {
  return Object.entries(config.steps).flatMap(([target, settings]) => [
    ...(settings.depends_on || []).map(source => ({ source, target })),
    ...(settings.type === 'excel_table' && settings.source ? [{ source: `source:${settings.source}`, target }] : []),
  ]);
}

export function connect(config, source, target) {
  const nodes = nodesFor(config);
  if (!nodes.some(n => n.id === source) || !config.steps[target]) throw new Error('Connect an existing node to a processing step.');
  if (source === target) throw new Error('A step cannot depend on itself.');
  if (source.startsWith('source:')) {
    if (config.steps[target].type !== 'excel_table') throw new Error('Connect a workbook to an Excel table step.');
    config.steps[target].source = source.slice(7);
    delete config.steps[target].source_path;
    return;
  }
  const edges = edgesFor(config);
  const reaches = (id, seen = new Set()) => {
    if (id === source) return true;
    if (seen.has(id)) return false;
    seen.add(id);
    return edges.filter(e => e.source === id).some(e => reaches(e.target, seen));
  };
  if (reaches(target)) throw new Error('That connection would create a cycle.');
  const deps = config.steps[target].depends_on || [];
  config.steps[target].depends_on = [...new Set([...deps, source])];
}

export function disconnect(config, source, target) {
  if (source.startsWith('source:')) delete config.steps[target].source;
  else config.steps[target].depends_on = (config.steps[target].depends_on || []).filter(id => id !== source);
}

export function layoutFor(config) {
  const nodes = nodesFor(config), edges = edgesFor(config), levels = {};
  function level(id, seen = new Set()) {
    if (levels[id] !== undefined) return levels[id];
    if (seen.has(id)) return 0;
    const parents = edges.filter(e => e.target === id).map(e => e.source);
    return levels[id] = parents.length ? 1 + Math.max(...parents.map(p => level(p, new Set([...seen, id])))) : 0;
  }
  nodes.forEach(n => level(n.id));
  const columns = {};
  nodes.forEach(n => (columns[levels[n.id]] ||= []).push(n.id));
  const maxRows = Math.max(1, ...Object.values(columns).map(c => c.length));
  const positions = {};
  for (const [column, ids] of Object.entries(columns)) {
    ids.forEach((id, index) => { positions[id] = { x: 40 + Number(column) * 265, y: 52 + ((maxRows - ids.length) / 2 + index) * 145 }; });
  }
  return positions;
}

export function removeNode(config, id) {
  if (id.startsWith('source:')) {
    const name = id.slice(7);
    delete config.sources[name];
    for (const step of Object.values(config.steps)) {
      if (step.type === 'excel_table' && step.source === name) delete step.source;
    }
  } else {
    delete config.steps[id];
    for (const step of Object.values(config.steps)) step.depends_on = (step.depends_on || []).filter(name => name !== id);
  }
}

export function renameNode(config, oldId, newName) {
  const node = nodesFor(config).find((item) => item.id === oldId);
  if (!node) throw new Error('Choose an existing asset to rename.');
  if (!/^[A-Za-z_][A-Za-z0-9_]*$/.test(newName)) {
    throw new Error('Use letters, numbers, and underscores; start with a letter or underscore.');
  }
  if (nodesFor(config).some((item) => item.id !== oldId && item.name.toLowerCase() === newName.toLowerCase())) {
    throw new Error('Choose a name that is not already used.');
  }
  if (newName === node.name) return oldId;

  const source = node.type === 'source';
  const collection = source ? config.sources : config.steps;
  if (source && node.settings.filename_mode == null) {
    node.settings.filename_mode = 'custom';
    node.settings.output_filename = `${node.name}.xlsx`;
  }
  const renamed = Object.fromEntries(Object.entries(collection).map(
    ([name, settings]) => [name === node.name ? newName : name, settings],
  ));
  if (source) {
    config.sources = renamed;
    for (const step of Object.values(config.steps)) {
      if (step.type === 'excel_table' && step.source === node.name) step.source = newName;
    }
    return `source:${newName}`;
  }
  config.steps = renamed;
  for (const step of Object.values(config.steps)) {
    if (step.depends_on) step.depends_on = step.depends_on.map((name) => name === node.name ? newName : name);
  }
  return newName;
}
