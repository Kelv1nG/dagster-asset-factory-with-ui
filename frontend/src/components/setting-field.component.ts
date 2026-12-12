import { Component, Input } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { FitColumnsDirective } from '../editor-directives';
import { isWorkbookSource } from '../lib/graph.mjs';

@Component({
  selector: 'wb-setting-field',
  templateUrl: './setting-field.component.html',
  styleUrl: './setting-field.component.css',
  imports: [FormsModule, FitColumnsDirective],
})
export class SettingFieldComponent {
  @Input() field: any;

  @Input() nodeId: any;

  @Input() sources: any = {};

  @Input() invalidValues: any;

  @Input() disabled: any;

  @Input() onchange: any;

  get draftKey() {
    return `${this.nodeId}:${this.field.key}`;
  }

  get invalid() {
    return Object.hasOwn(this.invalidValues, this.draftKey);
  }

  get value() {
    return this.invalid
      ? this.invalidValues[this.draftKey]
      : this.field.kind === 'json'
        ? JSON.stringify(this.field.value, null, 2)
        : this.field.value;
  }

  get workbookSources() {
    return Object.entries(this.sources || {}).filter(([, settings]) => isWorkbookSource(settings)).map(([name]) => name);
  }
}
