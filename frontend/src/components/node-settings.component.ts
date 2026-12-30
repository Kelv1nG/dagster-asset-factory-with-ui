import { Component, ElementRef, inject, Input } from '@angular/core';
import { inheritedLabel, publicationOptions } from '../lib/publication';
import { PreviewInputs } from '../lib/preview';
import { api } from '../lib/api.js';
import { nodeIssuePath, WorkbenchIssue } from '../lib/issues';
import { IssueListComponent } from './issue-list.component';
import { TYPES, compatible, nodesFor, nodeTypes, wouldCycle } from '../lib/graph.mjs';
import { addonFor, nodeAppearance, nodeType } from '../lib/addons.mjs';
import { manifestDigest, panels } from '@workbench/addon-registry';
import { AddOnFieldsComponent } from './addon-fields.component';
import { AddOnPanelComponent } from './addon-panel.component';
import {
  EXCEL_SELECTORS,
  FIELD_LABELS,
  columnPatternError,
  excelOutputColumns,
  excelSelectionMode,
  fieldsFor,
  sourceFilename,
  stopBodyMode,
} from '../lib/settings.js';
import { SqlChecksComponent } from './sql-checks.component';
import { IconComponent } from './icon.component';
import { SettingFieldComponent } from './setting-field.component';
import { AvailableTablesComponent } from './available-tables.component';
import { EmailTableSettingsComponent } from './email-table-settings.component';
import { IndividualValuesComponent } from './individual-values.component';
import { FormsModule } from '@angular/forms';
import { BodyDisclosureDirective, RevealInvalidDraftDirective } from '../editor-directives';

type PatternEntry = { type: 'header' | 'capture' | 'skip_blank'; name?: string };

@Component({
  selector: 'wb-node-settings',
  templateUrl: './node-settings.component.html',
  styleUrl: './node-settings.component.css',
  imports: [
    IconComponent,
    IssueListComponent,
    SqlChecksComponent,
    AddOnFieldsComponent,
    AddOnPanelComponent,
    SettingFieldComponent,
    AvailableTablesComponent,
    EmailTableSettingsComponent,
    IndividualValuesComponent,
    FormsModule,
    BodyDisclosureDirective,
    RevealInvalidDraftDirective,
  ],
})
export class NodeSettingsComponent {
  readonly publicationOptions = publicationOptions;
  readonly inheritedLabel = inheritedLabel;
  @Input() node: any;
  @Input() issue?: WorkbenchIssue;

  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef);

  get issuePath() {
    if (this.dirty || this.busy) return;
    const path = nodeIssuePath(this.node, this.issue?.field_path);
    if (path === 'sql' && this.sql[this.node.id] === undefined) return;
    if (path === 'outlook.folder' && this.manualMessage) return;
    if (path === 'outlook.manual_overrides' && !this.manualMessage) return;
    return path;
  }

  focusIssue() {
    const inspector = this.host.nativeElement.querySelector<HTMLElement>('#inspector');
    const target = inspector?.querySelector<HTMLElement>('[aria-describedby="node-issue"]');
    if (!target || target.matches(':disabled')) {
      const content = inspector?.querySelector('.inspector-content');
      if (content) content.scrollTop = 0;
      inspector?.focus();
      return;
    }
    for (let group = target.closest('details'); group; group = group.parentElement?.closest('details')) {
      group.open = true;
    }
    target.focus({ preventScroll: true });
    target.scrollIntoView?.({ block: 'center', inline: 'nearest' });
  }

  @Input() registry: any;

  @Input() addons: any[] = [];

  @Input() addonsDigest: string | null = null;

  @Input() config: any;

  @Input() sql: any;

  @Input() invalidValues: any;

  @Input() busy: any;

  @Input() tableSchemas: any;

  @Input() month: any;

  @Input() variant: string | null = null;

  @Input() runDisabled = false;

  @Input() location: any;

  @Input() statuses: any;

  @Input() onfield: any;

  @Input() onsql: any;

  @Input() ondependency: any;

  @Input() onrename: any;

  @Input() onremove: any;

  @Input() onrun: any;
  @Input() checkResults: any;
  @Input() inferredCheckInputs: Record<string, string[]> = {};
  @Input() checkErrors: Record<string, string> = {};
  @Input() oncheck: any;
  @Input() onchange: any;
  @Input() revision = '';
  @Input() dirty = false;
  @Input() canCheck = false;

  get type() {
    return this.node ? nodeAppearance(this.node, this.addons) : null;
  }

  get outlook() { return this.node?.settings.outlook; }
  get attachment() { return this.node?.settings.attachment; }

  get manualMessage() {
    return this.outlook?.manual_overrides?.find((item: any) =>
      item.period === this.month && (item.variant || null) === (this.variant || null));
  }

  setManualMessage(filename?: string) {
    const overrides = (this.outlook.manual_overrides || []).filter((item: any) => item !== this.manualMessage);
    if (filename !== undefined) {
      overrides.push({ period: this.month, ...(this.variant ? { variant: this.variant } : {}), filename });
    }
    this.onfield(this.node, 'outlook.manual_overrides', overrides);
  }

  editSubject(index: number, text?: string) {
    const subjects = [...this.outlook.subject];
    if (text === undefined) subjects.splice(index, 1);
    else subjects[index] = text;
    this.onfield(this.node, 'outlook.subject', subjects);
  }

  get compatibleSources() {
    return nodesFor(this.config).filter(parent => parent.type === 'source' &&
      compatible(parent, this.node, this.registry)).map(parent => parent.name);
  }

  get declaration() {
    return this.node && nodeTypes(this.node, this.registry);
  }

  get workbookChoices() {
    if (this.node?.type !== 'excel_table') return [];
    return nodesFor(this.config)
      .filter(parent => compatible(parent, this.node, this.registry) && !wouldCycle(this.config, parent.id, this.node.id))
      .map(parent => ({
        value: parent.type === 'source' ? parent.name : 'step:' + parent.name,
        label: parent.name,
      }));
  }

  get upstream() {
    return nodesFor(this.config).filter(parent => parent.id !== this.node.id &&
      (parent.type !== 'source' || compatible(parent, this.node, this.registry) ||
       this.node.settings.depends_on?.includes(parent.id))).map(parent => parent.id);
  }

  get fields() {
    if (!this.node || this.outlook || this.attachment || !Object.hasOwn(TYPES, nodeType(this.node))) return [];
    return fieldsFor(this.node);
  }

  private jsonPreviewKey = '';
  jsonEstimate: any = null;
  jsonError = '';
  jsonLoading = false;

  get mailVariant() {
    const source = this.node.settings.depends_on?.[0]?.slice(7);
    return this.config.sources?.[source]?.scope === 'shared' ? '_shared' : this.variant;
  }

  get jsonRequest() {
    const settings = this.node.settings;
    const source = this.config.sources?.[settings.depends_on?.[0]?.slice(7)];
    return { report_id: this.config.report_id, location: this.location, month: this.month,
      variant: this.variant, settings, source };
  }

  get invalidJsonDraft() {
    return Object.keys(this.invalidValues).some(key => key.startsWith(this.node.id + ':'));
  }

  async previewJson() {
    const request = this.jsonRequest;
    const key = this.jsonPreviewKey = JSON.stringify(request);
    this.jsonLoading = true;
    this.jsonError = '';
    this.jsonEstimate = null;
    try {
      const estimate = await api('/api/json-preview', 'POST', request);
      if (key === this.jsonPreviewKey) this.jsonEstimate = estimate;
    } catch (error) {
      if (key === this.jsonPreviewKey) this.jsonError = error.message;
    } finally {
      if (key === this.jsonPreviewKey) this.jsonLoading = false;
    }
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
    if (this.jsonPreviewKey && (this.node?.type !== 'json_table' || this.invalidJsonDraft ||
        this.busy || this.jsonPreviewKey !== JSON.stringify(this.jsonRequest))) {
      this.jsonPreviewKey = '';
      this.jsonLoading = false;
      this.jsonError = '';
      this.jsonEstimate = null;
    }
    this.previewInputs.update(
      [
        this.config?.report_id,
        this.month,
        this.variant,
        this.location,
        Boolean(this.manualMessage || this.attachment),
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
    const mailInput = Boolean(this.manualMessage || this.attachment);
    if (!this.datedFilename && !this.hasDelivery && !mailInput) return;
    const request = {
      report_id: this.config.report_id,
      month: this.month,
      location: this.location,
      ...(this.variant ? { variant: this.variant } : {}),
      output_filename: mailInput ? 'report.xlsx' : this.node.settings.output_filename,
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

  get addon() { return addonFor(this.addons, nodeType(this.node)); }

  get addonNode() {
    return this.node.type === 'source'
      ? { ...this.node, type: nodeType(this.node), settings: this.node.settings.addon.settings }
      : this.node;
  }

  get unavailable() {
    return this.node && !Object.hasOwn(TYPES, nodeType(this.node)) && !this.addon;
  }

  get hasPanel() {
    return !!this.addon?.panel && this.addonsDigest === manifestDigest && Object.hasOwn(panels, this.addon.id);
  }

  savedAddonSettings(): string { return JSON.stringify(this.node.settings, null, 2); }

  readonly FIELD_LABELS = FIELD_LABELS;
  readonly excelSelectors = EXCEL_SELECTORS;

  readonly excelSelectionMode = excelSelectionMode;

  readonly sourceFilename = sourceFilename;

  readonly stopBodyMode = stopBodyMode;

  readonly Object = Object;

  readonly Array = Array;

  toggleSharing(event: Event) {
    const input = event.target as HTMLInputElement;
    this.updateField('scope', input.checked);
    input.checked = this.node.settings.scope === 'shared';
  }

  updateField = (key: string, text: string | boolean) => this.onfield(this.node, key, text);

  columnsFor(field: { key: string; value: unknown }) {
    return excelOutputColumns(field.key, field.value);
  }

  readonly columnPatternError = columnPatternError;

  patternDrag: { entries: PatternEntry[]; source: number; before: number | null } | null = null;

  addPatternEntry(entries: PatternEntry[]) {
    this.onfield(this.node, 'column_pattern', [...entries, { type: 'header', name: '' }]);
  }

  setPatternEntry(entries: PatternEntry[], index: number, type: PatternEntry['type'], name = '') {
    const next = entries.slice();
    next[index] = type === 'skip_blank' ? { type } : { type, name };
    this.onfield(this.node, 'column_pattern', next);
  }

  private movePatternEntry(entries: PatternEntry[], source: number, destination: number) {
    if (source === destination) return;
    const next = entries.slice();
    const [entry] = next.splice(source, 1);
    next.splice(destination, 0, entry);
    this.onfield(this.node, 'column_pattern', next);
  }

  startPatternDrag(event: DragEvent, entries: PatternEntry[], source: number) {
    if (this.busy || event.target !== event.currentTarget) {
      event.preventDefault();
      return;
    }
    this.patternDrag = { entries, source, before: null };
    if (event.dataTransfer) {
      event.dataTransfer.effectAllowed = 'move';
      event.dataTransfer.setData('application/x-workbench-column', String(source));
    }
  }

  private patternDropPosition(event: DragEvent, index: number) {
    const row = (event.currentTarget as HTMLElement).getBoundingClientRect();
    return event.clientY >= row.top + row.height / 2 ? index + 1 : index;
  }

  previewPatternDrop(event: DragEvent, entries: PatternEntry[], index: number) {
    const drag = this.patternDrag;
    if (this.busy || drag?.entries !== entries) return;
    event.preventDefault();
    if (event.dataTransfer) event.dataTransfer.dropEffect = 'move';
    const before = this.patternDropPosition(event, index);
    drag.before = before === drag.source || before === drag.source + 1 ? null : before;
  }

  dropPatternEntry(event: DragEvent, entries: PatternEntry[], index: number) {
    const drag = this.patternDrag;
    if (this.busy || drag?.entries !== entries) return;
    event.preventDefault();
    this.patternDrag = null;
    const before = this.patternDropPosition(event, index);
    this.movePatternEntry(entries, drag.source, before > drag.source ? before - 1 : before);
  }

  reorderPatternWithKeyboard(event: KeyboardEvent, entries: PatternEntry[], index: number) {
    if (this.busy || !event.altKey || event.target !== event.currentTarget) return;
    const row = event.currentTarget as HTMLElement;
    if (event.key === 'ArrowUp' && index > 0) {
      event.preventDefault();
      this.movePatternEntry(entries, index, index - 1);
      (row.previousElementSibling as HTMLElement).focus();
    } else if (event.key === 'ArrowDown' && index < entries.length - 1) {
      event.preventDefault();
      this.movePatternEntry(entries, index, index + 1);
      (row.nextElementSibling as HTMLElement).focus();
    }
  }

  removePatternEntry(entries: PatternEntry[], index: number) {
    this.onfield(this.node, 'column_pattern', entries.filter((_, position) => position !== index));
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
}
