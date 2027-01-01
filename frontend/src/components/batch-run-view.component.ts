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

  readonly waitLabels = {
    outlook: 'Waiting for Outlook',
    capacity: 'Waiting for a run slot',
    preparation: 'Waiting for shared assets',
    earlier_report: 'Waiting for the previous report',
    paused: 'Waiting to resume',
  };

  status(item: any) {
    if (item.blocked_by_shared) return 'Blocked by shared assets';
    if (item.cancel_requested && !item.cancel_error && ['RUNNING', 'STARTING'].includes(item.status)) {
      return 'Canceling';
    }
    return this.waitLabels[item.wait_reason] || this.statusLabels[item.status] || item.status;
  }

  get items() {
    return this.batch?.items || [];
  }

  get failures() {
    return this.items.filter(({ status }) => ['FAILURE', 'INTERRUPTED'].includes(status));
  }

  get succeeded() {
    return this.items.filter(({ status }) => status === 'SUCCESS').length;
  }

  get canceled() {
    return this.items.filter(({ status }) => status === 'CANCELED').length;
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
