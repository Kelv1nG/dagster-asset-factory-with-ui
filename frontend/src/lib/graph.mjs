// Storage keys stay stable when the workflow labels change.
export const STAGE_LABELS = {
  sources: 'Sources',
  inputs: 'Extraction',
  processed: 'Processing',
  reports: 'Reports',
};
export const STAGES = Object.values(STAGE_LABELS);

export const TYPES = {
  source: { label: 'Workbook source', card: 'Workbook', category: STAGE_LABELS.sources, color: 'blue', symbol: 'file' },
  excel_table: { label: 'Import workbook data', card: 'Excel table', category: STAGE_LABELS.inputs, color: 'teal', symbol: 'table' },
  email_table: { label: 'Import email table', card: 'Email table', category: STAGE_LABELS.inputs, color: 'teal', symbol: 'table' },
  json_table: { label: 'JSON Table', card: 'JSON table', category: STAGE_LABELS.inputs, color: 'teal', symbol: 'table' },
  dbt_table: { label: 'Transform with SQL', card: 'SQL', category: STAGE_LABELS.processed, color: 'purple', symbol: 'code' },
  excel_report: { label: 'Build Excel report', card: 'Excel report', category: STAGE_LABELS.reports, color: 'orange', symbol: 'report' },
};

export const API_CHOICE = 'source:api';
export const API_APPEARANCE = { label: 'API Source', category: STAGE_LABELS.sources, color: 'blue', symbol: 'file' };
export const OUTLOOK_CHOICE = 'source:outlook';
export const ATTACHMENT_CHOICE = 'source:attachment';
export const OUTLOOK_APPEARANCE = { label: 'Outlook Mail', category: STAGE_LABELS.sources, color: 'blue', symbol: 'file' };
export const ATTACHMENT_APPEARANCE = { label: 'Outlook Attachment', category: STAGE_LABELS.sources, color: 'blue', symbol: 'file' };

export function attachmentFilename(attachment) {
  return attachment.output_filename?.trim() ? attachment.output_filename : attachment.filename;
}

export function nodeChoice({ settings, type }) {
  return type !== 'source' ? type : settings.addon?.id ??
    (settings.api ? API_CHOICE : settings.attachment ? ATTACHMENT_CHOICE : settings.outlook ? OUTLOOK_CHOICE : 'source');
}

export function nodeTypes(node, registry) {
  const { settings, type } = node;
  const kind = nodeChoice(node);
  if (!registry || !Object.hasOwn(registry, kind)) return null;
  const declaration = registry[kind];
  if (type !== 'source' || settings.addon || settings.api || settings.outlook) return declaration;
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
  if (downstream.type === 'json_table' && upstream.type !== 'source') throw new Error('JSON Table accepts a JSON source.');
  checkTypes(upstream, downstream, registry);
  if (downstream.type === 'source') {
    downstream.settings.attachment.mail = upstream.name;
    return;
  }
  if (downstream.type === 'email_table' || downstream.type === 'json_table') {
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

export const NODE_WIDTH = 210;
const COLUMN = NODE_WIDTH + 60;
const ROW = 164; // Includes the dotted asset check below a card.

function stageOf(node) {
  // Source add-ons are stored as sources. Other custom steps process data.
  return Object.hasOwn(TYPES, node.type) ? TYPES[node.type].category : STAGE_LABELS.processed;
}

function workflowColumns(nodes, edges) {
  const pending = new Map(nodes.map(node => [node.id, []]));
  for (const { source, target } of edges) pending.get(target)?.push(source);
  const columns = [];
  while (pending.size) {
    // A stage can span multiple columns. A workbook from a processor can
    // also feed another import, so dependencies take precedence over stage.
    const ready = nodes.filter(n => pending.get(n.id)?.every(id => !pending.has(id)));
    const stage = STAGES.find(s => ready.some(n => stageOf(n) === s));
    const column = ready.filter(n => stageOf(n) === stage);
    if (!column.length) {
      // Keep invalid cyclic drafts inspectable until validation reports them.
      columns.push(nodes.filter(n => pending.has(n.id)));
      break;
    }
    columns.push(column);
    for (const node of column) pending.delete(node.id);
  }
  return columns;
}

export function layoutFor(config, saved = {}) {
  const nodes = nodesFor(config);
  const positions = Object.fromEntries(nodes.filter(n => Object.hasOwn(saved, n.id)).map(n => [n.id, saved[n.id]]));
  if (Object.keys(positions).length === nodes.length) return positions;
  const columns = workflowColumns(nodes, edgesFor(config));
  const maxRows = Math.max(...columns.map(column => column.length));
  const occupied = Object.values(positions);
  columns.forEach((column, index) => {
    column.forEach((node, row) => {
      if (Object.hasOwn(positions, node.id)) return;
      const x = 30 + index * COLUMN;
      let y = 24 + ((maxRows - column.length) / 2 + row) * ROW;
      // Old layouts can contain just the cards the analyst moved.
      while (occupied.some(p => Math.abs(p.x - x) < NODE_WIDTH + 24 && Math.abs(p.y - y) < ROW)) y += ROW;
      positions[node.id] = { x, y };
      occupied.push(positions[node.id]);
    });
  });
  return positions;
}

export function stageBands(nodes, positions) {
  const groups = STAGES.map(stage => {
    const xs = nodes.filter(n => stageOf(n) === stage).map(n => positions[n.id].x);
    return { stage, count: xs.length, start: Math.min(...xs), end: Math.max(...xs) + NODE_WIDTH };
  }).filter(group => group.count);
  // A hand-arranged graph may mix stages. Show counts without implying
  // that an overlapping column belongs to only one stage.
  const mixed = groups.some((group, i) => i && group.start < groups[i - 1].end + 16);
  return groups.map(({ stage, count, start }, i) => ({
    stage, count, left: mixed ? null : i ? (groups[i - 1].end + start) / 2 : 0,
  }));
}

export function dependencyPath({ source, target }, positions) {
  const from = positions[source], to = positions[target];
  if (!from || !to) return '';
  const x1 = from.x + NODE_WIDTH + 6, x2 = to.x - 7;
  const y1 = from.y + 53, y2 = to.y + 53;
  if (x2 - x1 > NODE_WIDTH) {
    // For a connection that skips columns, use the closest clear gap
    // to the source port. Reserve the area below each card for checks.
    const between = Object.values(positions).filter(p => p.x > x1 && p.x + NODE_WIDTH < x2);
    const lanes = between.flatMap(p => [p.y - 12, p.y + ROW - 12]);
    const lane = lanes.sort((a, b) => Math.abs(a - y1) - Math.abs(b - y1))
      .find(y => y >= 8 && between.every(p => y <= p.y - 12 || y >= p.y + ROW - 12));
    if (lane != null) {
      return `M ${x1} ${y1} C ${x1 + 26} ${y1}, ${x1 + 18} ${lane}, ${x1 + 44} ${lane} ` +
        `H ${x2 - 44} C ${x2 - 18} ${lane}, ${x2 - 26} ${y2}, ${x2} ${y2}`;
    }
  }
  const curve = Math.max(40, Math.abs(x2 - x1) * 0.5);
  return `M ${x1} ${y1} C ${x1 + curve} ${y1}, ${x2 - curve} ${y2}, ${x2} ${y2}`;
}

export function removeNode(config, id, checkInputs = {}) {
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
      for (const name of Object.keys(checks)) {
        if (checkInputs[target + ':' + name]?.includes(id)) {
          throw new Error(`Update the SQL in check ${target}.${name} before removing ${id}.`);
        }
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
  if (source && !node.settings.api && !node.settings.addon && !node.settings.outlook && !node.settings.attachment && node.settings.filename_mode == null) {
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
    config.checks = Object.fromEntries(Object.entries(config.checks).map(([target, checks]) =>
      [target === oldId ? newName : target, checks]));
  }
  for (const step of Object.values(config.steps)) {
    if (step.depends_on) step.depends_on = step.depends_on.map((name) => name === node.name ? newName : name);
  }
  return newName;
}

export function changeScope(config, id, share, confirmChanges = message => window.confirm(message)) {
  const nodes = new Map(nodesFor(config).map(node => [node.id, node]));
  if ((config.variants?.length || 0) < 2 || !nodes.has(id) || nodes.get(id).type === 'excel_report') return false;
  const pending = new Set([id]);
  const edges = edgesFor(config);
  for (const current of pending) {
    for (const { source, target } of edges) {
      if ((share ? target : source) !== current) continue;
      const next = share ? source : target;
      if (nodes.has(next) && (nodes.get(next).settings.scope === 'shared') !== share) pending.add(next);
    }
  }
  if (pending.size > 1) {
    const action = share ? 'Share these upstream assets too?' : 'Run these downstream assets per variant too?';
    if (!confirmChanges(action + '\n\n' + [...pending].slice(1).join('\n'))) return false;
  }
  for (const key of pending) {
    const { settings } = nodes.get(key);
    if (share) settings.scope = 'shared';
    else delete settings.scope;
  }
  return true;
}
