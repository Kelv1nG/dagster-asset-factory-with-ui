import { Component, DoCheck, ElementRef, Input, ViewChild } from '@angular/core';
import { api } from '../lib/api.js';
import { StatusBadgeComponent } from './status-badge.component';
import { IconComponent } from './icon.component';
import { OutlookOriginComponent } from './outlook-origin.component';

@Component({
  selector: 'wb-run-activity',
  templateUrl: './run-activity.component.html',
  styleUrl: './run-activity.component.css',
  imports: [StatusBadgeComponent, IconComponent, OutlookOriginComponent],
})
export class RunActivityComponent implements DoCheck {
  @Input() run: any;

  @Input() files: any;

  get checks(): any[] { return Object.values(this.run?.checks || {}); }

  get publications() {
    return Object.entries(this.run?.publications || {}).map(([name, result]: [string, any]) => ({
      name, ...result, inputs: Object.values(result.inputs || {}) as any[],
    }));
  }

  get oversizedCells() {
    return Object.entries(this.run?.oversized_json_cells || {});
  }

  get missedMail(): string[] {
    return Object.keys(this.run?.mail_outcomes || {})
      .filter(id => this.run.mail_outcomes[id] === 'no_match' && this.run.nodes?.[id] === 'SUCCESS')
      .map(id => id.replace(/^source:/, ''));
  }

  get mailOutputs(): any[] {
    return (this.files || []).filter((file) => (file.attachment_revision || file.artifact_type === 'mail') && file.run_id === this.run?.id);
  }

  @Input() open: any;

  @Input() ontoggle: any;

  @Input() activeRun: any = null;

  @Input() canceling: any = false;

  @Input() oncancel: any;

  get canCancel() {
    return (
      this.activeRun?.backend === 'dagster-api' &&
      ['QUEUED', 'RUNNING', 'CANCELING'].includes(this.activeRun.status)
    );
  }

  tabs = [
    { id: 'run-activity', label: 'Run Activity', panel: 'run-activity-panel' },
    { id: 'diagnostics', label: 'Diagnostics', panel: 'diagnostics-panel' },
  ];

  selectedTab = 'run-activity';

  get awaitingLogs() {
    return ['QUEUED', 'RUNNING', 'CANCELING'].includes(this.run?.status);
  }

  @ViewChild('logElementRef', { static: false }) private logElementRef?: ElementRef<HTMLPreElement>;
  get logElement() {
    return this.logElementRef?.nativeElement;
  }

  deliveryUpdates: any = {};

  retrying = false;

  retryError = '';

  lines = '';
  private logs?: Array<{ time: number; message: string }>;
  private logsVisible = false;

  selectTab(id: any) {
    this.selectedTab = id;
    if (!this.open) this.ontoggle();
  }

  async retryDelivery(assetId: any) {
    const launchId = this.run.id;
    this.retrying = true;
    this.retryError = '';
    try {
      const result = await api(
        '/api/runs/' + encodeURIComponent(launchId) + '/deliveries/' + encodeURIComponent(assetId) + '/retry',
        'POST',
      );
      this.deliveryUpdates[launchId + '/' + assetId] = result;
    } catch (error) {
      if (this.run?.id === launchId) this.retryError = error.message;
    } finally {
      this.retrying = false;
    }
  }

  onTabKeydown(event: any, index: any) {
    let next;
    switch (event.key) {
      case 'ArrowLeft':
        next = (index + this.tabs.length - 1) % this.tabs.length;
        break;
      case 'ArrowRight':
        next = (index + 1) % this.tabs.length;
        break;
      case 'Home':
        next = 0;
        break;
      case 'End':
        next = this.tabs.length - 1;
        break;
      default:
        return;
    }
    event.preventDefault();
    this.selectTab(this.tabs[next].id);
    event.currentTarget.parentElement.querySelectorAll('[role="tab"]')[next].focus();
  }

  ngDoCheck(): void {
    const previous = this.lines;
    const logs = this.run?.logs;
    if (logs !== this.logs) {
      this.logs = logs;
      this.lines = (this.logs ?? [])
        .map((log) => new Date(log.time * 1000).toLocaleTimeString() + '  ' + log.message)
        .join('\n');
    }

    const visible = this.open && this.selectedTab === 'run-activity';
    const reopened = visible && !this.logsVisible;
    this.logsVisible = visible;
    if (!visible || !this.lines || (!reopened && this.lines === previous)) return;

    // Follow new lines unless the analyst has scrolled up to inspect an error.
    const element = this.logElement;
    const nearBottom = !element || element.scrollHeight - element.clientHeight - element.scrollTop < 40;
    if (reopened || nearBottom) {
      queueMicrotask(() => {
        if (this.logElement) this.logElement.scrollTop = this.logElement.scrollHeight;
      });
    }
  }
}
