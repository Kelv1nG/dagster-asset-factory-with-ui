import { Component, Input } from '@angular/core';
import { PreviewInputs } from '../lib/preview';
import { api } from '../lib/api.js';
import { TYPES, OUTLOOK_APPEARANCE, ATTACHMENT_APPEARANCE } from '../lib/graph.mjs';
import { addonFor, stepAppearance } from '../lib/addons.mjs';
import { manifestDigest, panels } from '@workbench/addon-registry';
import { AddOnFieldsComponent } from './addon-fields.component';
import { AddOnPanelComponent } from './addon-panel.component';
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
    AddOnFieldsComponent,
    AddOnPanelComponent,
    SettingFieldComponent,
    ReportBindingsComponent,
    FormsModule,
    BodyDisclosureDirective,
    RevealInvalidDraftDirective,
  ],
})
export class NodeSettingsComponent {
  @Input() node: any;

  @Input() addons: any[] = [];

  @Input() addonsDigest: string | null = null;

  @Input() config: any;

  @Input() sql: any;

  @Input() invalidValues: any;

  @Input() busy: any;

  @Input() bindingDraft: any;

  @Input() month: any;

  @Input() variant: string | null = null;

  @Input() runDisabled = false;

  @Input() location: any;

  @Input() onbindings: any;

  @Input() onfield: any;

  @Input() onsql: any;

  @Input() ondependency: any;

  @Input() onrename: any;

  @Input() onremove: any;

  @Input() onrun: any;

  get type() {
    if (this.outlook) return OUTLOOK_APPEARANCE;
    if (this.attachment) return ATTACHMENT_APPEARANCE;
    return this.node ? stepAppearance(this.node.type, this.addons) : null;
  }

  get outlook() { return this.node?.settings.outlook; }
  get attachment() { return this.node?.settings.attachment; }

  get outlookSources() {
    return Object.entries<any>(this.config.sources || {}).filter(([, source]) => source.outlook).map(([name]) => name);
  }

  get upstream() {
    if (!this.node) return [];
    const steps = Object.keys(this.config.steps).filter((name) => name !== this.node.id);
    if (this.node.type !== 'excel_table') {
      steps.push(...Object.entries<any>(this.config.sources || {}).filter(([, source]) => source.attachment)
        .map(([name]) => 'source:' + name));
    }
    return steps;
  }

  get fields() {
    return this.node && !this.outlook && !this.attachment && Object.hasOwn(TYPES, this.node.type) ? fieldsFor(this.node) : [];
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
        this.variant,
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
      ...(this.variant ? { variant: this.variant } : {}),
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

  get addon() { return addonFor(this.addons, this.node?.type); }

  get unavailable() {
    return this.node && !Object.hasOwn(TYPES, this.node.type) && !this.addon;
  }

  get hasPanel() {
    return !!this.addon?.panel && this.addonsDigest === manifestDigest && Object.hasOwn(panels, this.addon.id);
  }

  savedAddonSettings(): string { return JSON.stringify(this.node.settings, null, 2); }

  readonly FIELD_LABELS = FIELD_LABELS;

  readonly excelSelectionMode = excelSelectionMode;

  readonly sourceFilename = sourceFilename;

  readonly stopBodyMode = stopBodyMode;

  readonly Object = Object;

  readonly Array = Array;

  updateField = (key: string, text: string | boolean) => this.onfield(this.node, key, text);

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
