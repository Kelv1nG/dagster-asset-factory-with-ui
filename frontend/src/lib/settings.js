export function templateDestinationError(id, destination) {
  if (destination?.startsWith('data.') && destination !== 'data.' + id) {
    return `Asset ${id} writes ${destination}, but Excel reserves data for asset names. Use another schema or change the destination to data.${id} and update dependent SQL and templates.`;
  }
  return '';
}

export const FIELD_LABELS = {
  url: 'URL',
  records_path: 'Rows location',
  params: 'Query parameters',
  fields: 'Fields and types',
  expand: 'Array path to expand',
  row_limit: 'Maximum expanded rows',
  path: 'Workbook path',
  source_path: 'Workbook path',
  source: 'Workbook source',
  sheet: 'Worksheet',
  columns: 'Column headers',
  column_pattern: 'Exact column layout',
  individual_values: 'Individual values',
  table_name: 'Excel table name',
  extraction_mode: 'How to extract',
  within: 'Search within',
  occurrence: 'Matching occurrence',
  stop_body: 'Stop body',
  blank_rows: 'Consecutive blank rows',
  stop_before: 'Stop before marker text',
  stop_at: 'Stop at marker text',
  marker_header: 'Search in selected column',
  target_table: 'Destination table',
  column_types: 'Column type overrides',
  dbt_model: 'Model name',
  project_dir: 'dbt project folder',
  template_path: 'Template workbook',
  output_filename: 'Output filename',
  delivery_folder: 'Delivery folder',
};

const JSON_FIELDS = new Set(['columns', 'column_types', 'params', 'fields', 'expand']);

export function apiOrigin(url) {
  if (typeof url !== 'string' || !/^https:\/\/[^/]/i.test(url) || /[\\?#{}\s]/.test(url)) return '';
  try {
    const parsed = new URL(url);
    return parsed.username || parsed.password || parsed.port === '0' ? '' : parsed.origin;
  } catch {
    return '';
  }
}

export function stopBodyMode(settings) {
  if (settings.stop_before != null) return 'stop_before';
  if (settings.stop_at != null) return 'stop_at';
  return 'default';
}

export const EXCEL_SELECTORS = ['table_name', 'columns', 'column_pattern', 'individual_values'];

export function excelSelectionMode(settings) {
  if (settings.individual_values != null) return 'individual_values';
  if (settings.table_name != null) return 'table_name';
  return settings.column_pattern != null ? 'column_pattern' : 'columns';
}

export function excelOutputColumns(key, value) {
  if (!Array.isArray(value)) return [];
  if (key === 'individual_values') return value.map(valueName).filter(Boolean);
  const names = key === 'column_pattern'
    ? value.filter((entry) => entry?.type === 'header' || entry?.type === 'capture').map((entry) => entry.name)
    : value;
  return names.filter((name) => typeof name === 'string' && name.trim());
}

export function normalizeExcelHeader(name) {
  return name.normalize('NFKC').replace(/[\s_-]+/g, ' ').trim().toLowerCase();
}

export function columnPatternError(entries) {
  if (!Array.isArray(entries) || !entries.length) return 'Add at least one column.';
  const names = new Set();
  for (const [index, entry] of entries.entries()) {
    if (entry?.type === 'skip_blank') continue;
    if (entry?.type !== 'header' && entry?.type !== 'capture') {
      return `Choose a type for column ${index + 1}.`;
    }
    const name = typeof entry.name === 'string' ? normalizeExcelHeader(entry.name) : '';
    if (!name) return `Enter a name for column ${index + 1}.`;
    if (names.has(name)) return `Use a unique name for column ${index + 1}.`;
    names.add(name);
  }
  return entries.some((entry) => entry.type === 'header') ? '' : 'Add at least one Match header column.';
}

export function headerRangeError(settings) {
  const { header_row: start, header_row_end: end } = settings;
  if ([start, end].some(value => value != null && (!Number.isSafeInteger(value) || value < 1))) {
    return 'Header rows must be whole numbers starting at 1.';
  }
  if (end != null && (start == null || end < start)) {
    return 'Enter a From row and a To row at or after it.';
  }
  return '';
}

export function valueName(lookup) {
  return (lookup.output || lookup.anchor || '').trim();
}

export function individualValuesError(lookups) {
  if (!lookups.length) return 'Add at least one value.';
  const names = new Set();
  for (const [index, lookup] of lookups.entries()) {
    const problem = lookupError(lookup);
    if (problem) return `Value ${index + 1}: ${problem}`;
    const name = valueName(lookup).toLowerCase();
    if (names.has(name)) return `Value ${index + 1}: Choose a unique alias for “${valueName(lookup)}”.`;
    names.add(name);
  }
  return '';
}

function lookupError(lookup) {
  if (!lookup.anchor?.trim()) return 'Enter the text label to find.';
  if (!valueName(lookup) || valueName(lookup).startsWith('_')) return 'Choose an alias that does not start with an underscore.';
  const row = lookup.row_offset ?? 0;
  const column = lookup.column_offset ?? 1;
  if (!Number.isSafeInteger(row) || !Number.isSafeInteger(column)) return 'Use whole numbers for both offsets.';
  if (!row && !column) return 'Choose a cell at least one row or column away.';
  if (lookup.within != null) {
    try { parseSetting('within', lookup.within); } catch (error) { return error.message; }
  }
  const position = lookup.occurrence;
  if (position != null && !['first', 'last'].includes(position) &&
      (!Number.isSafeInteger(position) || position < 1)) return 'Enter a matching occurrence starting at 1.';
  return '';
}

function worksheetCell(address) {
  const parts = /^\$?([A-Za-z]{1,3})\$?([1-9][0-9]{0,6})$/.exec(address);
  if (!parts) return null;
  let column = 0;
  for (const letter of parts[1].toUpperCase()) column = column * 26 + letter.charCodeAt(0) - 64;
  const row = Number(parts[2]);
  return column <= 16384 && row <= 1048576 ? { column, row } : null;
}

export function parseSetting(key, text) {
  if (key === 'within') {
    const value = text.trim();
    if (!value) return null;
    const cells = value.split(':').map(worksheetCell);
    const [start, end] = cells;
    if (cells.length !== 2 || !start || !end || start.column > end.column || start.row > end.row) {
      throw new Error('Enter an ordered worksheet range such as A3:G500.');
    }
    return value;
  }
  if (key === 'occurrence' && typeof text === 'string') {
    const value = text.trim();
    if (!value) return null;
    if (!/^[1-9][0-9]*$/.test(value) || !Number.isSafeInteger(Number(value))) {
      throw new Error('Enter a whole number starting at 1.');
    }
    return Number(value);
  }
  if (key === 'target_table') {
    if (typeof text !== 'string' || !/^[A-Za-z_][A-Za-z0-9_]*\.[A-Za-z_][A-Za-z0-9_]*$/.test(text)) {
      throw new Error('Enter schema.table; each part must start with a letter or underscore and use only letters, numbers, or underscores.');
    }
    return text;
  }
  if (key === 'blank_rows') {
    const count = Number(text);
    if (!String(text).trim() || !Number.isSafeInteger(count) || count < 1) {
      throw new Error('Enter a whole number of at least 1.');
    }
    return count;
  }
  if (key === 'row_limit') {
    if (!text.trim()) return null;
    if (!/^[1-9][0-9]*$/.test(text) || Number(text) > 100000) throw new Error('Choose a row limit from 1 to 100000.');
    return Number(text);
  }
  if (key === 'expand') {
    const keys = JSON.parse(text.trim() || '[]');
    if (!Array.isArray(keys) || !keys.every(k => typeof k === 'string' && k.trim())) throw new Error('Use a list of JSON keys for one array.');
    return keys;
  }
  if (!JSON_FIELDS.has(key)) return text;
  if ((key === 'params' || key === 'fields') && !text.trim()) return {};
  const value = JSON.parse(text);
  if (key === 'columns') {
    if (!Array.isArray(value) || !value.every((item) => typeof item === 'string')) {
      throw new Error('Column headers must be a JSON list of strings.');
    }
  } else if (value === null || Array.isArray(value) || typeof value !== 'object') {
    throw new Error('Use a JSON object for these settings.');
  } else if (key === 'fields') {
    for (const [name, field] of Object.entries(value)) {
      if (name.trim() && (typeof field === 'string' ? field.trim() : Array.isArray(field?.path) && field.path.length &&
        field.path.every(k => typeof k === 'string' && k.trim()) && (field.type == null || typeof field.type === 'string' && field.type.trim()))) continue;
      throw new Error('Use a column name with a type or a path and optional type.');
    }
  } else if (key === 'params') {
    if (Object.entries(value).some(([k, v]) => !k.trim() || typeof v !== 'string')) {
      throw new Error('Use nonblank names and string values.');
    }
  }
  return value;
}

export function fieldsFor(node) {
  const settings = node.settings.api ?? node.settings;
  const keys = {
    source: node.settings.api ? ['url', 'params'] : ['path'],
    email_table: ['target_table'],
    json_table: ['target_table', 'records_path', 'fields', 'expand', 'row_limit'],
    excel_table: [
      settings.source_path !== undefined ? 'source_path' : 'source',
      'sheet',
      excelSelectionMode(settings),
      'target_table',
      ...(settings.individual_values ? [] : ['column_types']),
    ],
    dbt_table: [],
    excel_report: ['template_path', 'output_filename', 'delivery_folder'],
  }[node.type];
  const parent = settings.depends_on?.[0];
  const workbook = settings.source || (parent?.startsWith('source:') ? parent.slice(7) : parent ? 'step:' + parent : '');
  return keys.map((key) => ({
    key,
    label: FIELD_LABELS[key],
    kind: JSON_FIELDS.has(key) ? 'json' : key === 'source' ? 'source' : 'text',
    value: key === 'source' ? workbook : settings[key] ?? (key === 'expand' || key === 'columns' || key === 'column_pattern' ? [] : JSON_FIELDS.has(key) ? {} : key === 'project_dir' ? 'dbt' : ''),
  }));
}

export function sourceFilename(node, addons = []) {
  if (node.settings.api) return node.name + '.json';
  if (node.settings.addon) {
    const types = addons.find(item => item.id === node.settings.addon.id)?.output_types;
    return types?.map(type => type.toUpperCase()).join(' / ') || node.name;
  }
  if (node.settings.filename_mode === 'original') {
    return node.settings.path.split(/[\\/]/).pop();
  }
  return node.settings.output_filename ?? `${node.name}.${node.settings.path?.split(".").pop()?.toLowerCase() || "xlsx"}`;
}
