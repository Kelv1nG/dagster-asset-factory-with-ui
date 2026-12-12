import { Component, Input } from '@angular/core';
import { calendarPeriodOptions } from '../lib/periods.mjs';

@Component({
  selector: 'wb-period-picker',
  template: `
    <label [class.stacked]="stacked">
      <span>Report period</span>
      @if (periodType === 'quarterly' || periodType === 'annual') {
        <select [id]="controlId" aria-label="Report period" [value]="value"
                [disabled]="disabled" (change)="change($event)">
          @for (period of options; track period) {
            <option [value]="period" [selected]="period === value">{{ period }}</option>
          }
        </select>
      } @else {
        <input [id]="controlId" aria-label="Report period"
               [type]="periodType === 'daily' ? 'date' : 'month'" [value]="value"
               [min]="periodType === 'daily' ? '2026-10-01' : '2026-10'"
               [disabled]="disabled" (change)="change($event)" />
      }
    </label>
  `,
  styles: `
    label { display: flex; align-items: center; gap: 10px; color: var(--muted); font-size: 12px; }
    label.stacked { display: grid; gap: 6px; }
    input, select { width: 165px; padding: 7px 9px; border: 1px solid var(--border);
                    border-radius: 5px; background: var(--surface); color: var(--text); font-size: 14px; }
    @media (max-width: 820px) { label:not(.stacked) > span { display: none; } }
    @media (max-width: 600px) { input, select { width: 142px; } }
  `,
})
export class PeriodPickerComponent {
  @Input() controlId = 'month';
  @Input() periodType = 'monthly';
  @Input() value: string;
  @Input() stacked = false;
  @Input() disabled = false;
  @Input() selected: (value: string) => void;

  get options(): string[] {
    return calendarPeriodOptions(this.periodType);
  }

  change(event: Event): void {
    const input = event.currentTarget as HTMLInputElement | HTMLSelectElement;
    if (input.value && input.validity.valid) this.selected(input.value);
    else input.value = this.value;
  }
}
