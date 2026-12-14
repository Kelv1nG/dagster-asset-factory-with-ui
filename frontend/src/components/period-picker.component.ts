import { Component, Input } from '@angular/core';
import { calendarPeriodOptions, PERIOD_TYPES } from '../lib/periods.mjs';

@Component({
  selector: 'wb-period-picker',
  template: `
    <div class="period-controls">
      @if (typeChanged) {
        <label class="report-picker period-type">
          <span>Reporting period type</span>
          <select id="report-period-type" aria-label="Reporting period type"
                  [disabled]="typeDisabled" [value]="periodType"
                  (change)="typeChanged($any($event.currentTarget).value)">
            @for (option of periodTypes; track option[0]) {
              <option [value]="option[0]" [selected]="option[0] === periodType">{{ option[1] }}</option>
            }
          </select>
        </label>
      }
      <label class="report-picker" [class.stacked]="stacked">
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
      <ng-content></ng-content>
    </div>
  `,
  styles: `
    .period-controls { display: flex; flex-wrap: wrap; align-items: center; justify-content: flex-end; gap: 10px 16px; }
    .period-type select { width: auto; min-width: 110px; }
  `,
})
export class PeriodPickerComponent {
  @Input() controlId = 'month';
  @Input() periodType = 'monthly';
  @Input() value: string;
  @Input() stacked = false;
  @Input() disabled = false;
  @Input() selected: (value: string) => void;
  @Input() typeDisabled = false;
  @Input() typeChanged?: (value: string) => void;

  readonly periodTypes = PERIOD_TYPES;

  get options(): string[] {
    return calendarPeriodOptions(this.periodType);
  }

  change(event: Event): void {
    const input = event.currentTarget as HTMLInputElement | HTMLSelectElement;
    if (input.value && input.validity.valid) this.selected(input.value);
    else input.value = this.value;
  }
}
