import { Component, Input } from '@angular/core';
import { title } from '../lib/api.js';

@Component({
  selector: 'wb-status-badge',
  templateUrl: './status-badge.component.html',
})
export class StatusBadgeComponent {
  @Input() status: any = 'NOT_RUN';

  @Input() ready: any = false;

  get code(): string {
    return this.status || 'NOT_RUN';
  }

  get label() {
    return this.code === 'NOT_RUN' ? (this.ready ? 'Ready' : 'Not run') : title(this.code.toLowerCase());
  }

  readonly title = title;
}
