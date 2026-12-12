import { Component, ComponentRef, Input, OnChanges, ViewChild, ViewContainerRef } from '@angular/core';
import { panels } from '@workbench/addon-registry';

@Component({
  selector: 'wb-addon-panel',
  template: '<ng-template #host />',
})
export class AddOnPanelComponent implements OnChanges {
  @Input() addonId: string;
  @Input() node: unknown;
  @Input() invalidValues: Record<string, unknown>;
  @Input() busy: boolean;
  @Input() update: (key: string, value: string | boolean) => void;

  @ViewChild('host', { read: ViewContainerRef, static: true })
  private host: ViewContainerRef;
  private component: ComponentRef<any> | undefined;

  ngOnChanges(): void {
    const panel = panels[this.addonId];
    if (this.component?.componentType !== panel) {
      this.host.clear();
      this.component = panel ? this.host.createComponent(panel) : undefined;
      this.component?.instance.fieldChange.subscribe(({ key, value }) => this.update(key, value));
    }
    this.component?.setInput('node', this.node);
    this.component?.setInput('invalidValues', this.invalidValues);
    this.component?.setInput('busy', this.busy);
  }
}
