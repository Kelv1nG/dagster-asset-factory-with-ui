import { Component, EventEmitter, Input, Output } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { individualValuesError } from '../lib/settings.js';

type Lookup = {
  anchor: string;
  output?: string;
  data_type?: string;
  within?: string;
  row_offset?: number | string;
  column_offset?: number | string;
  occurrence?: number | string;
};

@Component({
  selector: 'wb-individual-values',
  templateUrl: './individual-values.component.html',
  styleUrl: './individual-values.component.css',
  imports: [FormsModule],
})
export class IndividualValuesComponent {
  @Input({ required: true }) lookups!: Lookup[];
  @Input() busy = false;
  @Input() issuePath?: string;
  @Output() edited = new EventEmitter<Lookup[]>();
  readonly error = individualValuesError;
  readonly offsets = [
    { key: 'row_offset', label: 'Row offset', fallback: 0 },
    { key: 'column_offset', label: 'Column offset', fallback: 1 },
  ] as const;

  mode(lookup: Lookup) {
    const pos = lookup.occurrence;
    if (pos == null) return 'unique';
    return pos === 'first' || pos === 'last' ? pos : 'number';
  }

  summary(lookup: Lookup) {
    const row = lookup.row_offset ?? 0;
    const col = lookup.column_offset ?? 1;
    if (typeof row !== 'number' || typeof col !== 'number' || (!row && !col)) return 'Check offsets';
    const match = lookup.occurrence;
    return [
      row ? Math.abs(row) + (row < 0 ? ' up' : ' down') : '',
      col ? Math.abs(col) + (col < 0 ? ' left' : ' right') : '',
      lookup.within,
      match != null ? 'Match ' + match : '',
      lookup.data_type,
    ].filter(Boolean).join(' · ');
  }

  add() {
    this.edited.emit([...this.lookups, { anchor: '' }]);
  }

  remove(index: number) {
    if (this.lookups.length > 1) this.edited.emit(this.lookups.filter((_, i) => i !== index));
  }

  change(index: number, key: keyof Lookup | 'match_mode', text: string) {
    const lookup = { ...this.lookups[index] };
    if (key === 'match_mode') {
      if (text === 'unique') delete lookup.occurrence;
      else lookup.occurrence = text === 'number' ? 1 : text;
    } else if (key === 'anchor') {
      lookup.anchor = text;
    } else if (key === 'within' || key === 'data_type' || key === 'output') {
      if (!text.trim()) delete lookup[key];
      else lookup[key] = key === 'data_type' ? text.trim().toUpperCase() : text;
    } else {
      // Keep intermediate edits (including a lone minus) visible until valid.
      lookup[key] = /^[+-]?\d+$/.test(text) ? Number(text) : text;
    }
    const updated = [...this.lookups];
    updated[index] = lookup;
    this.edited.emit(updated);
  }
}
