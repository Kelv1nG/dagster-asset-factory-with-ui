import { Component, Input } from '@angular/core';
import { PreviewInputs } from '../lib/preview';
import { api } from '../lib/api.js';
import { TYPES } from '../lib/graph.mjs';
import {
  FIELD_LABELS,
  excelSelectionMode,
  fieldsFor,
  sourceFilename,
  stopBodyMode,
} from '../lib/settings.js';
import { IconComponent } from './icon.component';
import { SettingFieldComponent } from './setting-field.component';
import { ReportBindingsComponent } from './report-bindings.component';
import { FormsModule } from '@angular/forms';
import { BodyDisclosureDirective, RevealInvalidDraftDirective } from '../editor-directives';

@Component({
  selector: 'wb-node-settings',
  templateUrl: './node-settings.component.html',
  styleUrl: './node-settings.component.css',
  imports: [
    IconComponent,
    SettingFieldComponent,
    ReportBindingsComponent,
    FormsModule,
    BodyDisclosureDirective,
    RevealInvalidDraftDirective,
  ],
})
export class NodeSettingsComponent {
  @Input() node: any;

  @Input() config: any;

  @Input() sql: any;

  @Input() invalidValues: any;

  @Input() busy: any;

  @Input() bindingDraft: any;

  @Input() month: any;

  @Input() location: any;

  @Input() onbindings: any;

  @Input() onfield: any;

  @Input() onsql: any;

  @Input() ondependency: any;

  @Input() onrename: any;

  @Input() onremove: any;

  @Input() onrun: any;

  get type() {
    return this.node ? TYPES[this.node.type] : null;
  }

  get upstream() {
    return this.node ? Object.keys(this.config.steps).filter((name) => name !== this.node.id) : [];
  }

  get fields() {
    return this.node ? fieldsFor(this.node) : [];
  }

  outputPreview: any = null;

  outputError = '';

  get datedFilename() {
    return this.node?.type === 'excel_report' && this.node.settings.output_filename?.includes('{{');
  }

  get hasDelivery() {
    return this.node?.type === 'excel_report' && Boolean(this.node.settings.delivery_folder?.trim());
  }

  changeDependency(event: any, name: any) {
    const checked = event.currentTarget.checked;
    if (!this.ondependency(name, this.node.id, checked)) event.currentTarget.checked = !checked;
  }

  private readonly previewInputs = new PreviewInputs();

  ngOnDestroy() {
    this.previewInputs.destroy();
  }

  ngDoCheck() {
    this.previewInputs.update(
      [
        this.config?.report_id,
        this.month,
        this.location,
        this.node?.settings.output_filename,
        this.node?.settings.delivery_folder,
        this.config?.output_storage,
      ],
      () => this.runPreview(),
    );
  }
  private runPreview(): void | (() => void) {
    this.outputPreview = null;
    this.outputError = '';
    if (!this.datedFilename && !this.hasDelivery) return;
    const request = {
      report_id: this.config.report_id,
      month: this.month,
      location: this.location,
      output_filename: this.node.settings.output_filename,
      report_storage: this.config.output_storage || {},
      delivery_folder: this.node.settings.delivery_folder,
    };
    let current = true;
    const timer = setTimeout(async () => {
      try {
        const preview = await api('/api/output-preview', 'POST', request);
        if (current) this.outputPreview = preview;
      } catch (error) {
        if (current) this.outputError = error.message;
      }
    }, 150);
    return () => {
      current = false;
      clearTimeout(timer);
    };
  }

  readonly TYPES = TYPES;

  readonly FIELD_LABELS = FIELD_LABELS;

  readonly excelSelectionMode = excelSelectionMode;

  readonly sourceFilename = sourceFilename;

  readonly stopBodyMode = stopBodyMode;

  readonly Object = Object;

  readonly Array = Array;

  updateField = (key: string, text: string) => this.onfield(this.node, key, text);

  columnsFor(field: { value: unknown }) {
    return Array.isArray(field.value)
      ? field.value.filter((column) => typeof column === 'string' && column.trim())
      : [];
  }

  worksheetField() {
    return this.fields.find((item) => item.key === 'sheet');
  }

  countOverrides(overrides: unknown) {
    return overrides && typeof overrides === 'object' && !Array.isArray(overrides)
      ? Object.keys(overrides).length
      : 0;
  }

  columnOverrideSummary(overrides: unknown, overrideCount: number) {
    return typeof overrides === 'string' && overrides.trim()
      ? 'Dynamic overrides'
      : overrideCount === 0
        ? 'No overrides'
        : overrideCount + ' override' + (overrideCount === 1 ? '' : 's');
  }

  handleReportBindingsChange = (entries: any) => {
    return this.onbindings(this.node, entries);
  };
}
