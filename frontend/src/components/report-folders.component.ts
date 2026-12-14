import { AfterViewInit, Component, ElementRef, Input, OnDestroy, ViewChild } from '@angular/core';
import { PreviewInputs } from '../lib/preview';
import { api, title } from '../lib/api.js';
import { FormsModule } from '@angular/forms';

@Component({
  selector: 'wb-report-folders',
  templateUrl: './report-folders.component.html',
  styleUrl: './report-folders.component.css',
  imports: [FormsModule],
})
export class ReportFoldersComponent implements AfterViewInit, OnDestroy {
  @Input() settings: any;

  @Input() busy: any;

  @Input() error: any;

  @Input() reportId: any;

  @Input() month: any;

  @Input() variant: string | null = null;

  @Input() location: any;

  @Input() outputFilename: any;

  @Input() onsubmit: any;

  @Input() oncancel: any;

  @ViewChild('dialogRef', { static: true }) private dialogRef?: ElementRef<HTMLDialogElement>;
  get dialog() {
    return this.dialogRef?.nativeElement;
  }

  sharedPath = '';

  defaultLocation = 'local';

  outputRoot = '';

  outputTemplate = '{report}/{period}/{stage}';

  preview = '';

  previewError = '';

  previewPending = true;

  ready = false;

  previewVersion = 0;

  private cleanup?: () => void;
  ngAfterViewInit() {
    queueMicrotask(() => {
      this.cleanup = this.mount() || undefined;
    });
  }
  ngOnDestroy() {
    this.cleanup?.();
    this.previewInputs.destroy();
  }
  private mount(): void | (() => void) {
    this.sharedPath = this.settings?.shared_reports_path || '';
    this.defaultLocation = this.settings?.default_location || 'local';
    this.outputRoot = this.settings?.output_root || '';
    this.outputTemplate = this.settings?.output_template || '{report}/{period}/{stage}';
    this.ready = true;
    this.dialog.showModal();
  }

  preferences() {
    return {
      shared_reports_path: this.sharedPath.trim() || null,
      default_location: this.sharedPath.trim() ? this.defaultLocation : 'local',
      output_root: this.outputRoot.trim() || null,
      output_template: this.outputTemplate.trim(),
    };
  }

  async checkPreview(proposal: any) {
    const version = ++this.previewVersion;
    this.previewPending = true;
    this.previewError = '';
    try {
      const result = await api('/api/output-preview', 'POST', {
        ...proposal,
        report_id: this.reportId,
        month: this.month,
        location: this.location,
        ...(this.variant ? { variant: this.variant } : {}),
        output_filename: this.outputFilename || 'report.xlsx',
      });
      if (version !== this.previewVersion) return false;
      this.preview = result.report_path;
      return true;
    } catch (error) {
      if (version === this.previewVersion) {
        this.preview = '';
        this.previewError = error.message;
      }
      return false;
    } finally {
      if (version === this.previewVersion) this.previewPending = false;
    }
  }

  changePath(event: any) {
    const previous = this.sharedPath;
    this.sharedPath = event.currentTarget.value;
    if (!previous && this.sharedPath.trim()) this.defaultLocation = 'shared';
    if (!this.sharedPath.trim()) this.defaultLocation = 'local';
  }

  async submit(event: any) {
    event.preventDefault();
    if (this.busy) return;
    const proposal = this.preferences();
    if (await this.checkPreview(proposal)) this.onsubmit(proposal);
  }

  private readonly previewInputs = new PreviewInputs();

  ngDoCheck() {
    this.previewInputs.update(
      [this.ready, this.preferences(), this.reportId, this.month, this.variant, this.location, this.outputFilename],
      () => this.runPreview(),
    );
  }
  private runPreview(): void | (() => void) {
    if (!this.ready) return;
    const proposal = this.preferences();
    this.previewVersion += 1; // A slow response must not preview an earlier edit.
    this.previewPending = true;
    const timer = setTimeout(() => this.checkPreview(proposal), 150);
    return () => {
      clearTimeout(timer);
      this.previewVersion += 1;
    };
  }

  readonly api = api;

  readonly title = title;

  readonly Boolean = Boolean;

  handleReportFoldersDialogCancel(event: any) {
    event.preventDefault();
    if (!this.busy) this.oncancel();
  }

  handleResetOutputLayoutClick() {
    this.outputTemplate = '{report}/{period}/{stage}';
  }
}
