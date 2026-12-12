import { Component, Input } from '@angular/core';
import { title } from '../lib/api.js';
import { StatusBadgeComponent } from './status-badge.component';
import { IconComponent } from './icon.component';

@Component({
  selector: 'wb-run-history',
  templateUrl: './run-history.component.html',
  imports: [StatusBadgeComponent, IconComponent],
})
export class RunHistoryComponent {
  @Input() runs: any;

  @Input() reportId: any;

  @Input() location: any = 'local';

  @Input() selectedRun: any;

  @Input() onselect: any;

  get entries() {
    return this.reportId
      ? this.runs.filter(
          (run) => run.report_id === this.reportId && (run.report_location || 'local') === this.location,
        )
      : this.runs;
  }

  startedAt(run: any) {
    return new Date(run.created_at).toLocaleString([], {
      month: 'short',
      day: 'numeric',
      hour: '2-digit',
      minute: '2-digit',
    });
  }

  readonly title = title;
}
