// Mock the public /api/workspace response.
export function nodeTypes(addons = []) {
  return {
    source: { input_types: [], output_types: ['xls', 'xlsx'] },
    'source:outlook': { input_types: [], output_types: ['mail'] },
    'source:attachment': { input_types: ['mail'], output_types: ['xls', 'xlsx', 'pdf', 'ppt', 'pptx'] },
    excel_table: { input_types: ['xls', 'xlsx'], output_types: ['duckdb'] },
    email_table: { input_types: ['mail'], output_types: ['duckdb'] },
    'source:api': { input_types: [], output_types: ['json'] },
    json_table: { input_types: ['json'], output_types: ['duckdb'] },
    dbt_table: { input_types: ['duckdb'], output_types: ['duckdb'] },
    excel_report: { input_types: ['duckdb'], output_types: ['xlsx'] },
    ...Object.fromEntries(addons.map(addon => [addon.id, {
      input_types: addon.input_types || [], output_types: addon.output_types || [],
    }])),
  };
}
