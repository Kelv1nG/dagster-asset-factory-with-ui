import { afterNextRender, AfterViewInit, Component, DoCheck, inject, Injector, OnDestroy, ViewChild } from '@angular/core';
import { Title } from '@angular/platform-browser';
import { loadTheme, setTheme, toggleTheme } from './lib/theme.js';
import { title } from './lib/api.js';
import { currentNodeIssues } from './lib/issues';
import { IssueListComponent } from './components/issue-list.component';
import { canOpenReport, compatibilityLabel, createWorkbench } from './lib/workbench.js';
import { createBatchRuns } from './lib/batch-runs.js';
import { periodFor } from './lib/periods.mjs';
import { SidebarComponent } from './components/sidebar.component';
import { IconComponent } from './components/icon.component';
import { ReportsViewComponent } from './components/reports-view.component';
import { BatchRunViewComponent } from './components/batch-run-view.component';
import { RunActivityComponent } from './components/run-activity.component';
import { RunHistoryComponent } from './components/run-history.component';
import { StatusBadgeComponent } from './components/status-badge.component';
import { WorkspacePanelsComponent } from './components/workspace-panels.component';
import { WorkflowCanvasComponent } from './components/workflow-canvas.component';
import { AssetsViewComponent } from './components/assets-view.component';
import { NodeSettingsComponent } from './components/node-settings.component';
import { NameDialogComponent } from './components/name-dialog.component';
import { ReportFoldersComponent } from './components/report-folders.component';
import { ExecutionSettingsComponent } from './components/execution-settings.component';
import { ReportOutputSettingsComponent } from './components/report-output-settings.component';
import { PeriodPickerComponent } from './components/period-picker.component';
import { FocusHeadingDirective } from './editor-directives';

@Component({
  selector: 'wb-app',
  templateUrl: './app.component.html',
  styleUrl: './app.component.css',
  imports: [
    SidebarComponent,
    IconComponent,
    IssueListComponent,
    ReportsViewComponent,
    BatchRunViewComponent,
    RunActivityComponent,
    RunHistoryComponent,
    StatusBadgeComponent,
    WorkspacePanelsComponent,
    WorkflowCanvasComponent,
    AssetsViewComponent,
    NodeSettingsComponent,
    NameDialogComponent,
    ReportFoldersComponent,
    ExecutionSettingsComponent,
    ReportOutputSettingsComponent,
    PeriodPickerComponent,
    FocusHeadingDirective,
  ],
  host: {
    '(window:beforeunload)': 'beforeUnload($event)',
  },
})
export class AppComponent implements AfterViewInit, DoCheck, OnDestroy {
  @ViewChild(RunActivityComponent) runActivity?: RunActivityComponent;
  @ViewChild(NodeSettingsComponent) private nodeSettings?: NodeSettingsComponent;
  private readonly injector = inject(Injector);
  private readonly documentTitle = inject(Title);
  private previousTitle = '';
  workbench = createWorkbench();

  model = this.workbench.state;

  batches = createBatchRuns();

  batchState = this.batches.state;
  private selectedBatchPeriod: string | null = null;

  get reportTitle() {
    return this.model.config ? title(this.model.reportId) : 'No report selected';
  }

  get dirtyReport() {
    return this.model.dirty ? { id: this.model.reportId, location: this.model.reportLocation } : null;
  }

  get dirtyReview() {
    return (
      this.dirtyReport &&
      this.batchState.review?.reports.some(
        ({ report_id, location }) =>
          report_id === this.dirtyReport.id && location === this.dirtyReport.location,
      )
    );
  }

  theme = loadTheme();

  get selectedNode() {
    return this.workbench.nodes.find((node) => node.id === this.model.selected);
  }

  get defaultDbtModelNames() {
    return this.workbench.nodes
      .filter(
        (node) =>
          node.type === 'dbt_table' &&
          (!node.settings.project_dir || node.settings.project_dir === 'dbt') &&
          typeof node.settings.dbt_model === 'string',
      )
      .map((node) => node.settings.dbt_model);
  }

  get latest() {
    return this.workbench.currentRun;
  }

  get nodeIssues() {
    return currentNodeIssues(this.model);
  }

  openIssueNode(id: string) {
    if (this.model.dirty || !this.workbench.nodes.some(node => node.id === id)) return;
    this.handleWorkflowCanvasSelect(id);
    afterNextRender(() => {
      if (this.nodeSettings?.node?.id === id) this.nodeSettings.focusIssue();
    }, { injector: this.injector });
  }

  reportOutputOpen = false;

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
    setTheme(this.theme);
    this.workbench.init();
    this.batches.poll();
    const polling = setInterval(() => Promise.all([this.workbench.poll(), this.batches.poll()]), 2000);
    return () => {
      clearInterval(polling);
      this.workbench.destroy();
    };
  }

  ngDoCheck(): void {
    const page =
      this.model.view === 'catalog'
        ? 'Reports'
        : this.model.view === 'run-history'
          ? 'Run history'
          : this.reportTitle;
    if (page === this.previousTitle) return;
    this.previousTitle = page;
    this.documentTitle.setTitle(page + ' · Report Workbench');
  }

  changeTheme() {
    this.theme = toggleTheme(this.theme);
    setTheme(this.theme);
  }

  duplicate() {
    this.workbench.copyReport();
  }

  async submitBatch() {
    if (this.dirtyReview) return;
    const accepted = await this.batches.submit();
    if (accepted) {
      this.batches.closeRun();
      this.model.view = 'run-history';
    }
  }

  async runReport() {
    const batch = await this.workbench.run();
    if (batch) {
      this.batches.show(batch);
      this.model.view = 'run-history';
    }
  }

  retryBatch(items: any, month: any) {
    const reports = new Map<string, { id: string; location: string; has_shared_assets?: boolean; selectedVariants: (string | null)[] }>();
    for (const { report_id: id, location, variant } of items) {
      const entry = this.model.workspace?.reports.find((report) =>
        report.id === id && (report.location || 'local') === (location || 'local'));
      if (entry && !canOpenReport(entry)) {
        this.batches.closeRun();
        return this.selectReportForView(id, location || 'local');
      }
      const key = `${location}/${id}`;
      if (!reports.has(key)) reports.set(key, { id, location, has_shared_assets: entry?.has_shared_assets, selectedVariants: [] });
      reports.get(key).selectedVariants.push(variant || null);
    }
    this.batches.beginReview([...reports.values()], month);
    this.model.view = 'catalog';
  }

  moveNode(id: string, position: { x: number; y: number }, positions: Record<string, { x: number; y: number }>) {
    this.model.layout = { ...positions, [id]: position };
    this.workbench.changed();
  }

  updateSql(id: any, text: any) {
    this.model.sql[id] = text;
    this.workbench.changed();
  }

  beforeUnload(event: any) {
    if (this.model.dirty) {
      event.preventDefault();
      event.returnValue = '';
    }
  }

  readonly title = title;
  readonly compatibilityLabel = compatibilityLabel;

  refreshReports = async () => {
    await this.workbench.refreshCatalog();
    this.handleReportsViewSelect([]);
  };

  readonly Boolean = Boolean;

  selectReportForView = (id: string, location: string) => {
    this.batchState.review = null;
    return this.workbench.selectReport(id, location);
  };

  handleSidebarView = (view: any) => {
    if (view === 'catalog') {
      const catalog = this.model.workspace?.reports || [];
      this.handleReportsViewSelect(this.batchState.selectedReports.map((item) =>
        catalog.find((report) => report.id === item.id
          && (report.location || 'local') === (item.location || 'local')) || item));
    }
    this.model.view = view;
  };

  createReportForView = this.workbench.createReport.bind(this.workbench);

  forwardDuplicate = this.duplicate.bind(this);

  forwardChangeTheme = this.changeTheme.bind(this);

  handleSidebarFolders = () => {
    this.workbench.notify();
    this.model.foldersOpen = true;
  };

  openExecutionSettings = () => {
    this.workbench.notify();
    this.model.executionSettingsOpen = true;
  };

  handleReportsViewSelect = (reports: any) => {
    this.batchState.selectedReports = reports.filter(canOpenReport);
    const type = this.batchState.selectedReports[0]?.period_type || 'monthly';
    this.batchState.month = periodFor(type, this.selectedBatchPeriod);
  };

  handleReportsViewPeriod = (month: string) => {
    this.selectedBatchPeriod = month;
    this.batchState.month = month;
  };

  selectPeriod = this.workbench.selectMonth.bind(this.workbench);
  selectPeriodType = this.workbench.setPeriodType.bind(this.workbench);

  get variants(): string[] { return this.model.config?.variants || []; }

  get requestFields() {
    const fields = new Map([['month', { id: 'month', label: 'report period' }]]);
    if (this.variants.length) fields.set('variant', { id: 'run-variant', label: 'variant' });
    return fields;
  }

  addVariant(event: Event, input: HTMLInputElement) {
    event.preventDefault();
    if (this.workbench.addVariant(input.value)) input.value = '';
    input.focus();
  }

  get sharedReports() {
    return (this.batchState.review?.reports || []).filter((item: any) => item.refresh_shared !== undefined);
  }

  get refreshCount() {
    return this.sharedReports.filter((item: any) => item.refresh_shared).length;
  }

  setRefreshAll(checked: boolean) {
    for (const item of this.sharedReports) item.refresh_shared = checked;
  }

  get batchRunLabel() {
    const items = this.batchState.reviewItems;
    const noun = items.some((item) => item.variant)
      ? (items.length === 1 ? 'variant' : 'runs')
      : (items.length === 1 ? 'report' : 'reports');
    return `Run ${items.length} ${noun}`;
  }

  get runReportLabel() {
    if (this.workbench.activeRun) return 'Running…';
    if (this.model.variantScope) return `Run variant ${this.model.variantScope}`;
    if (this.variants.length) return `Run all ${this.variants.length} ${this.variants.length === 1 ? 'variant' : 'variants'}`;
    return 'Run report';
  }

  handleReportsViewReview = () => {
    return this.batches.beginReview();
  };

  handleBatchRunViewSelect = (id: any) => {
    return this.batches.select(id);
  };

  resumeForView = this.batches.resume.bind(this.batches);

  cancelBatchRunForView = this.batches.cancel.bind(this.batches);

  forwardRetryBatch = this.retryBatch.bind(this);

  openRunForView = this.batches.openRun.bind(this.batches);

  closeRunForView = this.batches.closeRun.bind(this.batches);

  handleRunHistorySelect = (run: any) => {
    return this.batches.openRun(run.id);
  };

  handleReportOutputSettingsClick() {
    this.reportOutputOpen = true;
  }

  handleButtonClick(view: any) {
    this.model.view = view;
  }

  handleWorkflowCanvasSelect = (id: any) => {
    this.model.selected = id;
  };

  forwardMoveNode = this.moveNode.bind(this);

  changeConnectionForView = this.workbench.changeConnection.bind(this.workbench);

  handleWorkflowCanvasDisconnect = (source: any, target: any) => {
    return this.workbench.changeConnection(source, target, false);
  };

  handleWorkflowCanvasAdd = (type: any) => {
    this.model.dialog = { action: 'add', type };
  };

  handleWorkflowCanvasArrange = () => {
    this.model.layout = {};
    this.workbench.changed();
  };

  toastForView = this.workbench.toast.bind(this.workbench);

  selectRunForView = this.workbench.selectRun.bind(this.workbench);


  updateFieldForView = this.workbench.updateField.bind(this.workbench);

  forwardUpdateSql = this.updateSql.bind(this);

  renameForView = this.workbench.rename.bind(this.workbench);

  removeForView = this.workbench.remove.bind(this.workbench);

  runAssetForView = this.workbench.runAsset.bind(this.workbench);

  cancelRunForView = this.workbench.cancelRun.bind(this.workbench);

  handleRunActivityToggle = () => {
    this.model.activityOpen = !this.model.activityOpen;
  };

  existingNamesValue() {
    return this.workbench.nodes
      .filter((node) => this.model.dialog.action !== 'rename' || node.id !== this.model.dialog.nodeId)
      .map((node) => node.name);
  }

  submitNameForView = this.workbench.submitName.bind(this.workbench);

  handleNameDialogCancel = () => {
    this.model.dialog = null;
  };

  outputFilenameValue() {
    return Object.values<{ type: string; output_filename?: string }>(this.model.config?.steps || {}).find(
      (step) => step.type === 'excel_report',
    )?.output_filename;
  }

  configureFoldersForView = this.workbench.configureFolders.bind(this.workbench);

  handleReportFoldersCancel = () => {
    this.model.foldersOpen = false;
  };

  handleReportOutputSettingsApply = (storage: any, publication: Record<string,string>) => {
    if (Object.keys(publication).length) this.model.config.publication = publication;
    else delete this.model.config.publication;
    if (Object.keys(storage).length || this.model.config.storage_path)
      this.model.config.output_storage = storage;
    else delete this.model.config.output_storage;
    this.reportOutputOpen = false;
    this.workbench.changed();
  };

  handleReportOutputSettingsCancel = () => {
    this.reportOutputOpen = false;
  };
}
