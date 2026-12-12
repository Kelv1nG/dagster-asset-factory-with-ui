import { Component, Input } from '@angular/core';
import { FormsModule } from '@angular/forms';

@Component({
  selector: 'wb-addon-fields',
  imports: [FormsModule],
  template: `
    @for (field of fields; track field.key) {
      <label class="field">
        <span>{{ field.label }}</span>
        @switch (field.kind) {
          @case ('checkbox') {
            <input
              type="checkbox"
              [attr.data-addon-field]="field.key"
              [checked]="value(field) === true"
              [disabled]="busy"
              (change)="update(field.key, $any($event.target).checked)"
            />
          }
          @case ('select') {
            <select
              [attr.data-addon-field]="field.key"
              [ngModel]="value(field) ?? ''"
              [ngModelOptions]="{ standalone: true }"
              [required]="field.required"
              [disabled]="busy"
              (change)="update(field.key, $any($event.target).value)"
            >
              <option value="">Choose an option</option>
              @for (option of field.options; track option) {
                <option [value]="option">{{ option }}</option>
              }
            </select>
          }
          @default {
            <input
              type="text"
              [attr.data-addon-field]="field.key"
              [value]="value(field) ?? ''"
              [required]="field.required"
              [disabled]="busy"
              (input)="update(field.key, $any($event.target).value)"
            />
          }
        }
      </label>
    }
  `,
})
export class AddOnFieldsComponent {
  @Input() fields: {key: string; label: string; kind: string; options?: string[]; required?: boolean}[] = [];
  @Input() node: {id: string; settings: Record<string, unknown>};
  @Input() invalidValues: Record<string, unknown> = {};
  @Input() busy = false;
  @Input() update: (key: string, value: string | boolean) => void;

  value(field: {key: string}): unknown {
    return this.invalidValues[this.node.id + ':' + field.key] ?? this.node.settings[field.key];
  }
}
