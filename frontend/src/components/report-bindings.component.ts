import { Component, Input } from '@angular/core';
import { bindingEntries, bindingNameError, bindingsFromYaml, bindingTypes } from '../lib/settings.js';
import { FormsModule } from '@angular/forms';

@Component({
  selector: 'wb-report-bindings',
  templateUrl: './report-bindings.component.html',
  styleUrl: './report-bindings.component.css',
  imports: [FormsModule],
})
export class ReportBindingsComponent {
  @Input() settings: any;

  @Input() draft: any;

  @Input() disabled: any;

  @Input() onchange: any;

  get entries() {
    return this.draft ?? bindingEntries(this.settings);
  }

  get yaml() {
    return bindingsFromYaml(this.settings);
  }

  add() {
    let number = 1;
    while (this.entries.some((entry) => entry.name === `binding_${number}`)) number++;
    this.onchange([...this.entries, { id: Symbol(), name: `binding_${number}`, type: 'row', sql: '' }]);
  }

  update(id: any, field: any, value: any) {
    this.onchange(this.entries.map((entry) => (entry.id === id ? { ...entry, [field]: value } : entry)));
  }

  readonly bindingEntries = bindingEntries;

  readonly bindingNameError = bindingNameError;

  readonly bindingsFromYaml = bindingsFromYaml;

  readonly bindingTypes = bindingTypes;

  readonly Boolean = Boolean;

  showSection(type: any) {
    return typeof this.settings[`${type}_bindings`] === 'string';
  }

  handleButtonClick(entry: any) {
    return this.onchange(this.entries.filter((other) => other.id !== entry.id));
  }
}
