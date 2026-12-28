import { excelSelectionMode } from './settings.js';

export interface WorkbenchIssue {
  code: string;
  severity: 'error' | 'warning' | 'info';
  title: string;
  message: string;
  suggestion?: string;
  asset_id?: string;
  field_path?: string | null;
  diagnostic_id?: string;
}

// Only expose paths that are editable in the current extraction mode.
export function excelIssuePath(settings: any, path?: string | null): string | undefined {
  if (!path) return;
  const mode = excelSelectionMode(settings);
  if (path === 'source_path' && settings.source_path !== undefined) return path;
  if (path === 'sheet' || (path === 'column_types' && mode !== 'individual_values')) return path;
  if (mode !== 'individual_values') {
    if (path === mode || (mode !== 'table_name' && (path === 'within' || path === 'occurrence'))) return path;
    return;
  }
  const match = /^individual_values\.(0|[1-9]\d*)(?:\.(anchor|within|occurrence))?$/.exec(path);
  if (match && settings.individual_values[match[1]]) return path;
}

// Backend paths are data, never selectors. Only map controls owned by this editor.
export function nodeIssuePath(node: any, path?: string | null): string | undefined {
  if (!node || !path) return;
  const settings = node.settings;
  switch (node.type) {
    case 'excel_table':
      return excelIssuePath(settings, path);
    case 'excel_report':
      return path === 'template_path' ? path : undefined;
    case 'json_table':
      return ['records_path', 'fields', 'expand'].includes(path) ? path : undefined;
    case 'dbt_table':
      return ['sql', 'target_table', 'expected_output'].includes(path) ? path : undefined;
    case 'email_table': {
      if (['required_headers', 'header_row', 'occurrence'].includes(path)) return path;
      const match = /^mappings\.(0|[1-9]\d*)\.(source|data_type)$/.exec(path);
      const columns = settings.mappings ?? settings.required_headers.filter((name: string) => name.trim());
      if (match && columns[match[1]]) return path;
      return;
    }
    case 'source':
      if (settings.api && ['url', 'params'].includes(path)) return path;
      if (settings.path !== undefined && path === 'path') return path;
      if (settings.attachment && ['attachment.filename', 'attachment.fallback_path'].includes(path)) return path;
      if (settings.outlook && ['outlook.folder', 'outlook.manual_overrides'].includes(path)) return path;
  }
}

// Run Activity describes one launch. asset_nodes also includes earlier launches.
export function activityIssues(run: any): WorkbenchIssue[] {
  if (!run) return [];
  const issues: WorkbenchIssue[] = [...(run.issues || [])];
  if (run.status === 'CANCELED' || run.status === 'INTERRUPTED') return issues;

  const explained = new Set(issues.filter(i => i.severity === 'error').map(i => i.asset_id));
  for (const [asset_id, status] of Object.entries(run.nodes || {})) {
    if (status === 'FAILURE' && !explained.has(asset_id)) {
      issues.push({
        asset_id, code: 'execution.unknown', severity: 'error', title: 'Step failed',
        message: 'No explanation was recorded for this step.',
        suggestion: 'Check the inputs or open Diagnostics for the process output.',
      });
    }
  }
  const failedCheck = Object.values(run.checks || {}).some((check: any) =>
    check.status === 'ERROR' || (check.blocking && check.status === 'FAILED'));
  if (run.status === 'FAILURE' && run.events_complete !== false && !run.error &&
      !failedCheck && !issues.some(i => i.severity === 'error')) {
    issues.push({
      code: 'execution.failed', severity: 'error', title: 'Run failed',
      message: 'The report engine did not identify a failed step.',
      suggestion: 'Open Diagnostics or share the run ID with support.',
    });
  }
  return issues;
}

// History is newest first. A selective run only supersedes the nodes it touched.
export function currentNodeIssues(model: any): Map<string, WorkbenchIssue> {
  const result = new Map<string, WorkbenchIssue>();
  const seen = new Set<string>();
  for (const run of model.runs) {
    if (run.report_id !== model.reportId || run.month !== model.month ||
        (run.report_location || 'local') !== model.reportLocation ||
        (run.variant || null) !== model.browseVariant) continue;
    if (run.source_revision && run.source_revision === model.revision) {
      for (const issue of run.issues || []) {
        const id = issue.asset_id;
        if (id && !seen.has(id) && run.nodes?.[id] === 'FAILURE' && issue.severity === 'error') {
          result.set(id, issue);
        }
      }
    }
    for (const id of Object.keys(run.nodes || {})) seen.add(id);
  }
  return result;
}
