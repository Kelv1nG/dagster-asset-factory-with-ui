import { Component, Input } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { api } from '../lib/api.js';
import { headerRangeError } from '../lib/settings.js';

type Mapping = { source: string; output?: string; data_type?: string };
type Settings = {
  depends_on?: string[];
  required_headers: string[];
  header_row?: number;
  header_row_end?: number;
  occurrence?: number;
  mappings?: Mapping[];
};
type Preview = {
  position: number;
  headers: string[];
  columns: string[];
  source_rows: string[][];
  duplicates?: string[];
  row_count: number;
  sample: (string | null)[][];
  occurrence: number | null;
};

@Component({
  selector: 'wb-email-table-settings',
  templateUrl: './email-table-settings.component.html',
  styleUrl: './email-table-settings.component.css',
  imports: [FormsModule],
})
export class EmailTableSettingsComponent {
  @Input() settings: Settings;
  @Input() issuePath?: string;
  @Input() sources: string[] = [];
  @Input() report: string;
  @Input() month: string;
  @Input() location: string;
  @Input() variant: string | null;
  @Input() needsVariant = false;
  @Input() busy = false;
  @Input() update: (key: string, value: unknown) => void;

  tables: Preview[] | null = null;
  loading = false;
  error = '';
  private scope = '';
  private currentSettings?: Settings;
  private requestId = 0;
  private refreshTimer?: ReturnType<typeof setTimeout>;
  anchor: { position: number; row: number } | null = null;
  get rangeError() { return headerRangeError(this.settings); }

  get source() { return this.settings.depends_on?.[0]?.slice(7) || ''; }

  get columns(): Mapping[] {
    return this.settings.mappings ?? this.settings.required_headers
      .filter(name => name.trim()).map(source => ({ source }));
  }

  get mailScope() {
    return {
      report_id: this.report, source: this.source, location: this.location, month: this.month,
      variant: this.variant || null,
    };
  }

  ngDoCheck() {
    const key = JSON.stringify(this.mailScope);
    if (key !== this.scope || this.currentSettings !== this.settings) {
      this.currentSettings = this.settings;
      this.scope = key;
      this.closePreview();
    }
  }

  closePreview() {
    clearTimeout(this.refreshTimer);
    this.anchor = null;
    this.requestId++;
    this.tables = null;
    this.loading = false;
    this.error = '';
  }

  ngOnDestroy() {
    this.closePreview();
  }

  setRange(start?: number, end?: number) {
    this.anchor = null;
    if (this.settings.header_row === start && this.settings.header_row_end === end) return;
    this.update('header_row', start);
    this.update('header_row_end', end);
    this.update('occurrence', null);
    clearTimeout(this.refreshTimer);
    this.requestId++;
    this.error = '';
    if (this.tables || this.loading) {
      this.loading = !this.rangeError;
      if (this.loading) this.refreshTimer = setTimeout(() => this.preview(), 160);
    }
  }

  pickRow(position: number, row: number) {
    if (this.anchor?.position === position) {
      const first = this.anchor.row;
      this.setRange(Math.min(row, first), Math.max(row, first));
    } else {
      this.anchor = { position, row };
    }
  }

  selected(position: number, row: number) {
    if (this.anchor) return this.anchor.position === position && this.anchor.row === row;
    const { header_row: start, header_row_end: end } = this.settings;
    return start != null && row >= start && row <= (end ?? start);
  }

  async preview() {
    const id = ++this.requestId;
    this.error = '';
    this.loading = true;
    try {
      const tables = await api('/api/email-tables', 'POST', {
        ...this.mailScope, header_row: this.settings.header_row, header_row_end: this.settings.header_row_end,
      });
      if (id === this.requestId) this.tables = tables;
    } catch (error) {
      if (id === this.requestId) this.error = error.message;
    } finally {
      if (id === this.requestId) this.loading = false;
    }
  }

  choose(table: Preview) {
    this.update('required_headers', table.headers);
    this.update('occurrence', table.occurrence);
    this.update('mappings', null);
    this.closePreview();
  }

  editHeaders(value: string) {
    this.update('required_headers', value ? value.split('\n') : []);
    if (this.settings.occurrence != null) this.update('occurrence', null);
  }

  edit(index: number, key: keyof Mapping, value: string) {
    const next = [...this.columns];
    const column = { ...next[index], [key]: value };
    if (!value && key !== 'source') delete column[key];
    next[index] = column;
    this.update('mappings', next);
  }

  add() {
    this.update('mappings', [...this.columns, { source: '' }]);
  }

  remove(index: number) {
    this.update('mappings', this.columns.filter((_, i) => i !== index));
  }

  moveUp(index: number) {
    const next = [...this.columns];
    [next[index - 1], next[index]] = [next[index], next[index - 1]];
    this.update('mappings', next);
  }
}
