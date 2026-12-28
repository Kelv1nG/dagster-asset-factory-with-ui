import { Component, Input } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { FitColumnsDirective } from '../editor-directives';

@Component({
  selector: 'wb-setting-field',
  templateUrl: './setting-field.component.html',
  styleUrl: './setting-field.component.css',
  imports: [FormsModule, FitColumnsDirective],
})
export class SettingFieldComponent {
  @Input() field: any;
  @Input() issuePath?: string;

  @Input() nodeId: any;

  @Input() workbookChoices: any[] = [];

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


}
