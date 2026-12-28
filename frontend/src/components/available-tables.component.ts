import { Component, Input } from '@angular/core';
import { excelOutputColumns, excelSelectionMode, templateDestinationError } from '../lib/settings.js';
import { StatusBadgeComponent } from './status-badge.component';

type TableSchema = { table: string; columns: string[] };

@Component({
  selector: 'wb-available-tables',
  templateUrl: './available-tables.component.html',
  styleUrl: './available-tables.component.css',
  imports: [StatusBadgeComponent],
})
export class AvailableTablesComponent {
  @Input() inputs: string[] = [];
  @Input() steps: Record<string, any> = {};
  @Input() schemas: Record<string, TableSchema> = {};
  @Input() statuses: Record<string, string> = {};

  readonly runExpressions = [
    ['Full date', '{{ run.period.calendar_end | date("MMMM D, YYYY") }}'],
    ['Short date', '{{ run.period.calendar_end | date("MMM D, YYYY") }}'],
    ['Numeric date', '{{ run.period.calendar_end | date("MM-DD-YYYY") }}'],
    ['Period start', '{{ run.period.calendar_start }}'],
    ['Period end', '{{ run.period.calendar_end }}'],
    ['Business start', '{{ run.period.business_start }}'],
    ['Business end', '{{ run.period.business_end }}'],
    ['Quarter', '{{ run.quarter.label }}'],
    ['Quarter key', '{{ run.quarter.key }}'],
    ['Quarter range', '{{ run.quarter.calendar_start | date("M/YY") }} - {{ run.quarter.calendar_end | date("M/YY") }}'],
    ['Quarter end', '{{ run.quarter.calendar_end }}'],
    ['Previous quarter', '{{ run.previous_quarter.label }}'],
    ['Variant, when configured', '{{ run.variant }}'],
  ];

  copyStatus = '';
  private resetCopy?: ReturnType<typeof setTimeout>;

  ngOnDestroy() {
    clearTimeout(this.resetCopy);
  }

  describe(id: string) {
    const step = this.steps[id];
    const previous = this.schemas[id];
    const name: string = step?.target_table || previous?.table || '';
    const reference = 'data.' + id;
    const issue = templateDestinationError(id, name) || (id.startsWith('_')
      ? 'This asset name is private. Rename it without the leading underscore to use it under data.'
      : '');
    const single = (step?.type === 'dbt_table' && step.expected_output === 'single_row')
      || (step?.type === 'excel_table' && step.individual_values != null);
    const mode = step && excelSelectionMode(step);
    const configured: string[] = step?.type === 'json_table' ? Object.keys(step.fields || {})
      : step?.type === 'email_table'
      ? (step.mappings?.map(column => column.output || column.source) ?? step.required_headers)
      : step?.type === 'excel_table' ? excelOutputColumns(mode, step[mode]) : [];
    const dynamic = configured.some(column => column.includes('{{'));
    const discovered = (!configured.length || dynamic) && previous?.table === name;
    const columns = discovered ? previous.columns : configured.filter(column => !column.includes('{{'));
    const fields = columns.map(column => {
      const key = /^[a-zA-Z][a-zA-Z0-9_]*$/.test(column) ? '.' + column : '[' + JSON.stringify(column) + ']';
      return { column, expression: column.startsWith('_') ? '' : '{{ ' + (single ? reference : 'row') + key + ' }}' };
    });
    const loop = '{% for row in ' + reference + ' %}';
    return { name, reference, issue, single, fields, loop, discovered, pending: dynamic && !discovered };
  }

  async copy(expression: string) {
    try {
      await navigator.clipboard.writeText(expression);
      this.copyStatus = 'Expression copied';
    } catch {
      this.copyStatus = 'Select the expression and copy it manually.';
    }
    clearTimeout(this.resetCopy);
    this.resetCopy = setTimeout(() => { this.copyStatus = ''; }, 3000);
  }
}
