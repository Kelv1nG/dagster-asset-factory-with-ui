export const FIELD_LABELS = {
  path: 'Workbook path',
  source_path: 'Workbook path',
  source: 'Workbook source',
  sheet: 'Worksheet',
  columns: 'Column headers',
  table_name: 'Excel table name',
  target_table: 'Destination table',
  column_types: 'Column type overrides',
  dbt_model: 'Model name',
  project_dir: 'dbt project folder',
  template_path: 'Template workbook',
  output_filename: 'Output filename',
  table_bindings: 'Table bindings',
  scalar_bindings: 'Scalar bindings',
};

const JSON_FIELDS = new Set(['columns', 'column_types', 'table_bindings', 'scalar_bindings']);

export function parseSetting(key, text) {
  if (!JSON_FIELDS.has(key)) return text;
  const value = JSON.parse(text);
  if (key === 'columns') {
    if (!Array.isArray(value) || !value.every((item) => typeof item === 'string')) {
      throw new Error('Column headers must be a JSON list of strings.');
    }
  } else if (value === null || Array.isArray(value) || typeof value !== 'object') {
    throw new Error('Use a JSON object for these settings.');
  }
  return value;
}

export function fieldsFor(node) {
  const settings = node.settings;
  const keys = {
    source: ['path'],
    excel_table: [
      settings.source_path !== undefined ? 'source_path' : 'source',
      'sheet',
      settings.table_name !== undefined ? 'table_name' : 'columns',
      'target_table',
      'column_types',
    ],
    dbt_table: ['dbt_model', 'project_dir'],
    excel_report: ['template_path', 'output_filename', 'table_bindings', 'scalar_bindings'],
  }[node.type];
  return keys.map((key) => ({
    key,
    label: FIELD_LABELS[key],
    kind: JSON_FIELDS.has(key) ? 'json' : key === 'source' ? 'source' : 'text',
    value: settings[key] ?? (key === 'columns' ? [] : JSON_FIELDS.has(key) ? {} : key === 'project_dir' ? 'dbt' : ''),
  }));
}
