import { Component, input, output } from '@angular/core';

interface WorkplaceNode {
  id: string;
  settings: { operation?: string };
}

@Component({
  selector: 'workplace-node-settings',
  template: `
    <label>
      Operation
      <input
        type="text"
        required
        [value]="invalidValues()[node().id + ':operation'] ?? node().settings.operation ?? ''"
        [attr.aria-invalid]="hasInvalidOperation() ? true : null"
        [disabled]="busy()"
        (input)="operationChanged($event)"
      />
    </label>
  `,
})
export class WorkplaceNodeSettingsComponent {
  readonly node = input.required<WorkplaceNode>();
  readonly invalidValues = input<Record<string, string>>({});
  readonly busy = input(false);
  readonly fieldChange = output<{ key: string; value: string }>();

  hasInvalidOperation(): boolean {
    return Object.hasOwn(this.invalidValues(), this.node().id + ':operation');
  }

  operationChanged(event: Event): void {
    const input = event.target as HTMLInputElement;
    this.fieldChange.emit({ key: 'operation', value: input.value });
  }
}
