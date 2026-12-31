import { Component, Input } from '@angular/core';
import { title } from '../lib/api.js';
import { FormsModule } from '@angular/forms';

@Component({
  selector: 'wb-batch-run-view',
  templateUrl: './batch-run-view.component.html',
  styleUrl: './batch-run-view.component.css',
  imports: [FormsModule],
})
export class BatchRunViewComponent {
  @Input() records: any;

  @Input() batch: any;

  @Input() working: any;

  @Input() unfinished: any;

  @Input() onselect: any;

  @Input() onresume: any;

  @Input() oncancel: any;

  @Input() onretry: any;

  @Input() onrun: any;

  statusLabels = {
    QUEUED: 'Waiting',
    WAITING: 'Waiting',
    STARTING: 'Starting',
    RUNNING: 'Running',
    PAUSED: 'Paused',
    COMPLETE: 'Finished',
    SUCCESS: 'Succeeded',
    FAILURE: 'Failed',
    CANCELED: 'Canceled',
    INTERRUPTED: 'Interrupted',
  };

  get items() {
    return this.batch?.items || [];
  }

  get failures() {
    return this.items.filter(({ status }) => ['FAILURE', 'INTERRUPTED'].includes(status));
  }

  get succeeded() {
    return this.items.filter(({ status }) => status === 'SUCCESS').length;
  }

  dateLabel(timestamp: any) {
    return new Date(timestamp).toLocaleString([], {
      month: 'short',
      day: 'numeric',
      hour: '2-digit',
      minute: '2-digit',
    });
  }

  readonly title = title;
}
