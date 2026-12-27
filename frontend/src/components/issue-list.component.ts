import { Component, Input, output } from '@angular/core';
import { WorkbenchIssue } from '../lib/issues';

@Component({
  selector: 'wb-issue-list',
  templateUrl: './issue-list.component.html',
  styleUrl: './issue-list.component.css',
})
export class IssueListComponent {
  @Input({ required: true }) issues: WorkbenchIssue[] = [];
  @Input() mode: 'request' | 'activity' | 'settings' = 'request';
  @Input() currentNodes?: Map<string, WorkbenchIssue>;
  @Input() canFocusField = false;
  @Input() requestFields?: Map<string, { id: string; label: string }>;
  readonly focusField = output<void>();
  readonly openNode = output<string>();
  readonly diagnostics = output<void>();

  focusRequestField(id: string) {
    document.getElementById(id)?.focus();
  }
}
