export const TYPES = {
  source: { label: 'Workbook source', category: 'Sources', color: 'blue', symbol: 'file' },
  excel_table: { label: 'Import workbook data', category: 'Processing', color: 'teal', symbol: 'table' },
  email_table: { label: 'Import email table', category: 'Processing', color: 'teal', symbol: 'table' },
  api_table: { label: 'Import API table', category: 'Processing', color: 'teal', symbol: 'table' },
  dbt_table: { label: 'Transform with SQL', category: 'Processing', color: 'purple', symbol: 'code' },
  excel_report: { label: 'Build Excel report', category: 'Reports', color: 'orange', symbol: 'report' },
};

export const OUTLOOK_CHOICE = 'source:outlook';
export const ATTACHMENT_CHOICE = 'source:attachment';
export const OUTLOOK_APPEARANCE = { label: 'Outlook Mail', category: 'Sources', color: 'blue', symbol: 'file' };
export const ATTACHMENT_APPEARANCE = { label: 'Outlook Attachment', category: 'Sources', color: 'blue', symbol: 'file' };

export function attachmentFilename(attachment) {
  return attachment.output_filename?.trim() ? attachment.output_filename : attachment.filename;
}

export function nodeTypes(node, registry) {
  const { settings, type } = node;
  const kind = type !== 'source' ? type : settings.addon?.id ??
    (settings.attachment ? ATTACHMENT_CHOICE : settings.outlook ? OUTLOOK_CHOICE : 'source');
  if (!registry || !Object.hasOwn(registry, kind)) return null;
  const declaration = registry[kind];
  if (type !== 'source' || settings.addon || settings.outlook) return declaration;
  const filename = (settings.attachment ? attachmentFilename(settings.attachment) : settings.path) ?? '';
  const suffix = filename.split('.').pop().toLowerCase();
  if (!declaration.output_types.includes(suffix) && filename.includes('{{')) return declaration;
  return { ...declaration, output_types: declaration.output_types.filter(value => value === suffix) };
}

export function compatible(upstream, downstream, registry) {
  const outputs = nodeTypes(upstream, registry)?.output_types || [];
  const inputs = nodeTypes(downstream, registry)?.input_types || [];
  return outputs.some(value => inputs.includes(value));
}

export function isWorkbookSource(settings, registry) {
  return compatible({ type: 'source', settings }, { type: 'excel_table', settings: {} }, registry);
}

function checkTypes(upstream, downstream, registry, saved = false) {
  if (!upstream || !downstream) throw new Error('Connect existing nodes.');
  const from = nodeTypes(upstream, registry), to = nodeTypes(downstream, registry);
  if (!from || !to) {
    if (saved) return; // Unavailable add-ons remain editable.
    throw new Error('Enable both nodes to check their input and output types.');
  }
  if (!compatible(upstream, downstream, registry)) {
    throw new Error(`${upstream.name} produces [${from.output_types.join(', ')}], but ${downstream.name} accepts [${to.input_types.join(', ')}].`);
  }
}

export function validateConnections(config, registry) {
  const nodes = new Map(nodesFor(config).map(node => [node.id, node]));
  for (const edge of edgesFor(config)) {
    checkTypes(nodes.get(edge.source), nodes.get(edge.target), registry, true);
  }
}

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
  return [
    ...Object.entries(config.sources || {}).flatMap(([name, settings]) => settings.attachment?.mail
      ? [{ source: `source:${settings.attachment.mail}`, target: `source:${name}` }] : []),
    ...Object.entries(config.steps).flatMap(([target, settings]) => [
      ...(settings.depends_on || []).map(source => ({ source, target })),
      ...(settings.type === 'excel_table' && settings.source ? [{ source: `source:${settings.source}`, target }] : []),
    ]),
  ];
}

export function wouldCycle(config, source, target) {
  const edges = edgesFor(config);
  const seen = new Set();
  function reaches(id) {
    if (id === source) return true;
    if (seen.has(id)) return false;
    seen.add(id);
    return edges.filter(edge => edge.source === id).some(edge => reaches(edge.target));
  }
  return reaches(target);
}

export function connect(config, source, target, registry) {
  const nodes = nodesFor(config);
  const upstream = nodes.find(node => node.id === source);
  const downstream = nodes.find(node => node.id === target);
  if (!upstream || !downstream) throw new Error('Connect existing nodes.');
  if (source === target) throw new Error('A step cannot depend on itself.');
  if (wouldCycle(config, source, target)) throw new Error('That connection would create a cycle.');
  checkTypes(upstream, downstream, registry);
  if (downstream.type === 'source') {
    downstream.settings.attachment.mail = upstream.name;
    return;
  }
  if (downstream.type === 'email_table') {
    downstream.settings.depends_on = [source];
    return;
  }
  if (downstream.type === 'excel_table') {
    delete downstream.settings.source_path;
    delete downstream.settings.source;
    delete downstream.settings.depends_on;
    if (upstream.type === 'source') downstream.settings.source = upstream.name;
    else downstream.settings.depends_on = [source];
    return;
  }
  const deps = config.steps[target].depends_on || [];
  config.steps[target].depends_on = [...new Set([...deps, source])];
}

export function disconnect(config, source, target) {
  if (target.startsWith('source:')) {
    const attachment = config.sources[target.slice(7)]?.attachment;
    if (attachment) delete attachment.mail;
  } else if (config.steps[target].type === 'excel_table' && source.startsWith('source:') && config.steps[target].source === source.slice(7)) {
    delete config.steps[target].source;
  }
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
    for (const settings of Object.values(config.sources)) {
      if (settings.attachment?.mail === name) delete settings.attachment.mail;
    }
    for (const step of Object.values(config.steps)) {
      if (step.type === 'excel_table' && step.source === name) {
        delete step.source;
      }
      if (step.depends_on?.includes(id)) step.depends_on = step.depends_on.filter(name => name !== id);
    }
  } else {
    for (const [target, checks] of Object.entries(config.checks || {})) {
      for (const [name, rule] of Object.entries(checks)) {
        if (rule.compare_with?.includes(id)) throw new Error(`Remove ${id} from check ${target}.${name} first.`);
      }
    }
    if (config.checks) delete config.checks[id];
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
  if (source && !node.settings.addon && !node.settings.outlook && !node.settings.attachment && node.settings.filename_mode == null) {
    node.settings.filename_mode = 'custom';
    node.settings.output_filename = `${node.name}.${node.settings.path?.split(".").pop()?.toLowerCase() || "xlsx"}`;
  }
  const renamed = Object.fromEntries(Object.entries(collection).map(
    ([name, settings]) => [name === node.name ? newName : name, settings],
  ));
  if (source) {
    config.sources = renamed;
    for (const settings of Object.values(config.sources)) {
      if (settings.attachment?.mail === node.name) settings.attachment.mail = newName;
    }
    for (const step of Object.values(config.steps)) {
      if (step.type === 'excel_table' && step.source === node.name) step.source = newName;
      if (step.depends_on?.includes(oldId)) step.depends_on = step.depends_on.map(id => id === oldId ? `source:${newName}` : id);
    }
    return `source:${newName}`;
  }
  config.steps = renamed;
  if (config.checks) {
    config.checks = Object.fromEntries(Object.entries(config.checks).map(([target, checks]) => {
      for (const rule of Object.values(checks)) {
        if (rule.compare_with) rule.compare_with = rule.compare_with.map(key => key === oldId ? newName : key);
      }
      return [target === oldId ? newName : target, checks];
    }));
  }
  for (const step of Object.values(config.steps)) {
    if (step.depends_on) step.depends_on = step.depends_on.map((name) => name === node.name ? newName : name);
  }
  return newName;
}
