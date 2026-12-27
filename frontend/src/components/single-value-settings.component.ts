import { Component, EventEmitter, Input, Output } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { singleValueError } from '../lib/settings.js';

type Lookup = {
  anchor: string;
  output?: string;
  within?: string;
  row_offset?: number | string;
  column_offset?: number | string;
  occurrence?: number | string;
};

@Component({
  selector: 'wb-single-value-settings',
  templateUrl: './single-value-settings.component.html',
  imports: [FormsModule],
  styles: [`
    :host { display: block; }
    .pair { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 120px), 1fr)); gap: 10px; }
    p { margin: 0 0 12px; color: var(--muted); font-size: 12px; line-height: 1.5; }
    p[role=status] { margin: 0; color: var(--danger); }
  `],
})
export class SingleValueSettingsComponent {
  @Input({ required: true }) lookup!: Lookup;
  @Input() kind = '';
  @Input() busy = false;
  @Output() edited = new EventEmitter<{ lookup: Lookup; kind: string }>();
  readonly error = singleValueError;
  readonly offsets = [
    { key: 'row_offset', label: 'Row offset', fallback: 0 },
    { key: 'column_offset', label: 'Column offset', fallback: 1 },
  ] as const;

  get mode() {
    const pos = this.lookup.occurrence;
    if (pos == null) return 'unique';
    return pos === 'first' || pos === 'last' ? pos : 'number';
  }

  get direction() {
    const row = this.lookup.row_offset ?? 0;
    const col = this.lookup.column_offset ?? 1;
    if (typeof row !== 'number' || typeof col !== 'number' || (!row && !col)) return '';
    const distance = (n: number, unit: string) => Math.abs(n) + ' ' + unit + (Math.abs(n) === 1 ? '' : 's');
    return [
      row ? distance(row, 'row') + (row < 0 ? ' above' : ' below') : '',
      col ? distance(col, 'column') + (col < 0 ? ' left' : ' right') : '',
    ].filter(Boolean).join(', ');
  }

  change(key: keyof Lookup | 'match_mode' | 'value_type', text: string) {
    const lookup = { ...this.lookup };
    let kind = this.kind;
    if (key === 'match_mode') {
      if (text === 'unique') delete lookup.occurrence;
      else lookup.occurrence = text === 'number' ? 1 : text;
    } else if (key === 'within') {
      if (text.trim()) lookup.within = text.trim();
      else delete lookup.within;
    } else if (key === 'value_type') {
      kind = text.toUpperCase().trim();
    } else if (key === 'anchor' || key === 'output') {
      lookup[key] = text;
    } else {
      // Keep intermediate edits (including a lone minus) visible until valid.
      lookup[key] = /^[+-]?\d+$/.test(text) ? Number(text) : text;
    }
    this.edited.emit({ lookup, kind });
  }
}
