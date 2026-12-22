import { AfterViewInit, Component, ElementRef, Input, OnDestroy, ViewChild } from '@angular/core';
import { canOpenReport, compatibilityLabel } from '../lib/workbench.js';
import { title } from '../lib/api.js';
import { IconComponent } from './icon.component';
import { PeriodPickerComponent } from './period-picker.component';
import { FormsModule } from '@angular/forms';

@Component({
  selector: 'wb-reports-view',
  templateUrl: './reports-view.component.html',
  styleUrl: './reports-view.component.css',
  imports: [IconComponent, FormsModule, PeriodPickerComponent],
})
export class ReportsViewComponent implements AfterViewInit, OnDestroy {
  @Input() reports: any;

  @Input() selected: any;

  @Input() month: any;

  @Input() working: any;

  @Input() dirtyReport: any;

  @Input() busyBatch: any;

  @Input() onselect: any;

  @Input() onperiod: any;

  @Input() onopen: any;

  @Input() oncreate: any;

  @Input() onreview: any;

  @Input() onrefresh: any;

  readonly canOpenReport = canOpenReport;
  readonly compatibilityLabel = compatibilityLabel;

  @ViewChild('headingRef', { static: true }) private headingRef?: ElementRef<HTMLElement>;
  get heading() {
    return this.headingRef?.nativeElement;
  }

  search = '';

  locationFilter = 'all';

  get query() {
    return this.search.trim().toLowerCase();
  }

  get visible() {
    return this.reports.filter(
      ({ id, location = 'local' }) =>
        (this.locationFilter === 'all' || location === this.locationFilter) &&
        (id.toLowerCase().includes(this.query) || title(id).toLowerCase().includes(this.query)),
    );
  }

  get selectedKeys() {
    return new Set(this.selected.map(this.reportKey));
  }

  get dirtySelected() {
    return this.dirtyReport && this.selectedKeys.has(this.reportKey(this.dirtyReport));
  }

  get unselectedVisible() {
    return this.visible.filter((report) => canOpenReport(report) && !this.selectedKeys.has(this.reportKey(report)));
  }

  private cleanup?: () => void;
  ngAfterViewInit() {
    queueMicrotask(() => {
      this.cleanup = this.mount() || undefined;
    });
  }
  ngOnDestroy() {
    this.cleanup?.();
  }
  private mount(): void | (() => void) {
    this.heading.focus({ preventScroll: true });
  }

  reportKey({ id, location = 'local' }: any) {
    return `${location}/${id}`;
  }

  removeReport(report: any) {
    const key = this.reportKey(report);
    this.onselect(this.selected.filter((entry) => this.reportKey(entry) !== key));
  }

  get periodType(): string {
    return this.selected[0]?.period_type || 'monthly';
  }

  get mixedPeriodTypes(): boolean {
    return this.selected.some((report) => (report.period_type || 'monthly') !== this.periodType);
  }

  readonly title = title;

  handleReportLocationFilterChange(event: any) {
    this.locationFilter = event.currentTarget.value;
  }

  handleSelectVisibleReportsClick() {
    return this.onselect([...this.selected, ...this.unselectedVisible]);
  }

  handleInputChange(event: any, checked: any, report: any) {
    return event.currentTarget.checked
      ? this.onselect([...this.selected, report])
      : this.removeReport(report);
  }
}
