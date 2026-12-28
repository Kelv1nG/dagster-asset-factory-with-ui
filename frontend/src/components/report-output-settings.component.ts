import { AfterViewInit, Component, ElementRef, Input, OnDestroy, ViewChild } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { publicationOptions } from '../lib/publication';
import { PreviewInputs } from '../lib/preview';
import { api } from '../lib/api.js';
import { STAGE_LABELS } from '../lib/graph.mjs';

@Component({
  selector: 'wb-report-output-settings',
  imports: [FormsModule],
  templateUrl: './report-output-settings.component.html',
  styleUrl: './report-output-settings.component.css',
})
export class ReportOutputSettingsComponent implements AfterViewInit, OnDestroy {
  @Input() storage: any;
  @Input() publication?: Record<string, string>;
  readonly options = publicationOptions;
  choices: Record<string, string> = {};

  @Input() defaults: any;

  @Input() reportId: any;

  @Input() month: any;

  @Input() variant: string | null = null;

  @Input() location: any;

  @Input() filename: any;

  @Input() writable: any;

  @Input() legacyPath: any;

  @Input() onapply: any;

  @Input() oncancel: any;

  @ViewChild('dialogRef', { static: true }) private dialogRef?: ElementRef<HTMLDialogElement>;
  get dialog() {
    return this.dialogRef?.nativeElement;
  }

  root = '';

  layout = '';

  preview: any = null;

  error = '';

  ready = false;

  pending = true;

  adoptAppSettings = false;

  get needsAdoption() {
    return (
      this.legacyPath && !this.storage && !this.adoptAppSettings && !this.root.trim() && !this.layout.trim()
    );
  }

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
    this.choices = { ...this.publication };
    this.root = this.storage?.root || '';
    this.layout = this.storage?.layout || '';
    this.ready = true;
    this.dialog.showModal();
  }

  proposal() {
    return Object.fromEntries(
      Object.entries({ root: this.root.trim(), layout: this.layout.trim() }).filter(([, value]) => value),
    );
  }

  private readonly previewInputs = new PreviewInputs();

  ngDoCheck() {
    this.previewInputs.update(
      [
        this.ready,
        this.proposal(),
        this.reportId,
        this.month,
        this.variant,
        this.location,
        this.filename,
        this.legacyPath,
        this.storage,
        this.adoptAppSettings,
      ],
      () => this.runPreview(),
    );
  }
  private runPreview(): void | (() => void) {
    if (!this.ready) return;
    const settings = this.proposal();
    const request: Record<string, unknown> = {
      report_id: this.reportId,
      month: this.month,
      location: this.location,
      ...(this.variant ? { variant: this.variant } : {}),
      output_filename: this.filename || 'report.xlsx',
    };
    if (!this.legacyPath || this.storage || this.adoptAppSettings || Object.keys(settings).length)
      request.report_storage = settings;
    let current = true;
    this.pending = true;
    this.error = '';
    const timer = setTimeout(async () => {
      try {
        const result = await api('/api/output-preview', 'POST', request);
        if (current) this.preview = result;
      } catch (failure) {
        if (current) {
          this.error = failure.message;
          this.preview = null;
        }
      } finally {
        if (current) this.pending = false;
      }
    }, 150);
    return () => {
      current = false;
      clearTimeout(timer);
    };
  }

  readonly api = api;

  readonly stageLabels: Record<string, string> = STAGE_LABELS;

  readonly Object = Object;

  readonly Boolean = Boolean;

  handleDialogCancel(event: any) {
    event.preventDefault();
    this.oncancel();
  }

  handleFormSubmit(event: any) {
    event.preventDefault();
    if (this.writable && !this.needsAdoption && !this.pending && !this.error) this.onapply(this.proposal(), this.choices);
  }

  handleButtonClick() {
    this.root = '';
    this.layout = '';
    this.adoptAppSettings = true;
  }
}
