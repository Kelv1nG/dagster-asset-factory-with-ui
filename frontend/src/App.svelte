<script>
  import { onMount } from 'svelte';
  import Sidebar from './components/Sidebar.svelte';
  import Icon from './components/Icon.svelte';
  import StatusBadge from './components/StatusBadge.svelte';
  import WorkflowCanvas from './components/WorkflowCanvas.svelte';
  import NodeSettings from './components/NodeSettings.svelte';
  import AssetsView from './components/AssetsView.svelte';
  import RunHistory from './components/RunHistory.svelte';
  import RunActivity from './components/RunActivity.svelte';
  import ReportsView from './components/ReportsView.svelte';
  import BatchRunView from './components/BatchRunView.svelte';
  import NameDialog from './components/NameDialog.svelte';
  import WorkspacePanels from './components/WorkspacePanels.svelte';
  import ReportFolders from './components/ReportFolders.svelte';
  import ReportOutputSettings from './components/ReportOutputSettings.svelte';
  import { createWorkbench } from './lib/workbench.svelte.js';
  import { createBatchRuns } from './lib/batch-runs.svelte.js';
  import { loadTheme, setTheme, toggleTheme } from './lib/theme.js';
  import { title } from './lib/api.js';

  const workbench = createWorkbench();
  const model = workbench.state;
  const batches = createBatchRuns();
  const batchState = batches.state;
  const dirtyReport = $derived(model.dirty ? { id: model.reportId, location: model.reportLocation } : null);
  const dirtyReview = $derived(dirtyReport && batchState.review?.reports.some(
    ({ report_id, location }) => report_id === dirtyReport.id && location === dirtyReport.location,
  ));
  let theme = $state(loadTheme());
  const selectedNode = $derived(workbench.nodes.find((node) => node.id === model.selected));
  const defaultDbtModelNames = $derived(workbench.nodes
    .filter((node) => node.type === 'dbt_table'
      && (!node.settings.project_dir || node.settings.project_dir === 'dbt')
      && typeof node.settings.dbt_model === 'string')
    .map((node) => node.settings.dbt_model));
  const latest = $derived(workbench.currentRun);
  let reportOutputOpen = $state(false);

  onMount(() => {
    setTheme(theme);
    workbench.init();
    batches.poll();
    const polling = setInterval(() => Promise.all([workbench.poll(), batches.poll()]), 2000);
    return () => {
      clearInterval(polling);
      workbench.destroy();
    };
  });

  function changeTheme() {
    theme = toggleTheme(theme);
    setTheme(theme);
  }

  function duplicate() {
    workbench.copyReport();
  }

  async function submitBatch() {
    if (dirtyReview) return;
    const accepted = await batches.submit();
    if (accepted) {
      batches.closeRun();
      model.view = 'run-history';
    }
  }

  function retryBatch(items, month) {
    batches.beginReview(items.map(({ report_id, location }) => ({ id: report_id, location })), month);
    model.view = 'catalog';
  }

  function focusHeading(element) {
    element.focus({ preventScroll: true });
  }

  function moveNode(id, position) {
    model.layout[id] = position;
    workbench.changed();
  }

  function updateSql(id, text) {
    model.sql[id] = text;
    workbench.changed();
  }

  function beforeUnload(event) {
    if (model.dirty) {
      event.preventDefault();
      event.returnValue = '';
    }
  }
</script>

<svelte:head><title>{model.view === 'catalog' ? 'Reports' : model.view === 'run-history' ? 'Run history' : title(model.reportId)} · Report Workbench</title></svelte:head>
<svelte:window onbeforeunload={beforeUnload} />

<Sidebar
  workspace={model.workspace}
  reportId={model.reportId}
  reportLocation={model.reportLocation}
  view={model.view}
  busy={!model.config || workbench.busy}
  createBusy={!model.workspace || workbench.busy}
  working={model.working}
  {theme}
  onreport={workbench.selectReport}
  onview={(view) => { model.view = view; }}
  oncreate={workbench.createReport}
  onduplicate={duplicate}
  ontheme={changeTheme}
  onfolders={() => { workbench.notify(); model.foldersOpen = true; }}
/>

<main>
  <header class="topbar">
    <div><Icon name="folder" size={16} /><span>Workspace</span><span class="divider">/</span><strong>Reports</strong></div>
    <span id="build-id" class="prototype-tag" title="Application build">Build {model.workspace?.build_id || 'development'}</span>
  </header>

  {#if model.view === 'catalog'}
    {#if batchState.review}
      <section class="section-card workspace-card" aria-labelledby="batch-review-heading">
        <header class="section-card-heading">
          <div><h2 id="batch-review-heading" tabindex="-1" use:focusHeading>Review batch</h2><p>Report period · {batchState.review.month}</p></div>
        </header>
        <ul class="batch-review-list">
          {#each batchState.review.reports as report (`${report.location}/${report.report_id}`)}
            <li>{title(report.report_id)} <span class="count-tag">{title(report.location)}</span></li>
          {/each}
        </ul>
        {#if dirtyReview}
          <p class="notice">Save the selected report with unsaved changes before starting this batch.</p>
        {/if}
        {#if batchState.error}<p id="batch-submit-error" class="notice" role="status">{batchState.error}</p>{/if}
        <div class="batch-actions">
          <button class="button secondary" disabled={batchState.working} onclick={batches.cancelReview}>Back to reports</button>
          <button id="submit-batch" class="button primary" disabled={batchState.working || dirtyReview} onclick={submitBatch}>
            {#if batchState.working}Submitting…{:else}Run {batchState.review.reports.length} {batchState.review.reports.length === 1 ? 'report' : 'reports'}{/if}
          </button>
        </div>
      </section>
    {:else}
      {#if batchState.error}<p class="notice" role="status">{batchState.error}</p>{/if}
      <ReportsView reports={model.workspace?.reports || []} selected={batchState.selectedReports}
        month={batchState.month} working={model.working || !model.workspace} {dirtyReport}
        busyBatch={batches.busyBatch} onselect={(reports) => { batchState.selectedReports = reports; }}
        onperiod={(month) => { batchState.month = month; }} onopen={workbench.selectReport}
        oncreate={workbench.createReport} onreview={() => batches.beginReview()} />
    {/if}
  {:else if model.view === 'run-history'}
    <div class="workspace-history">
      <h1 tabindex="-1" use:focusHeading>Run history</h1>
      {#if batchState.error}<p class="notice" role="status">{batchState.error}</p>{/if}
      <BatchRunView records={batchState.records} batch={batches.selected}
        working={batchState.working} unfinished={batches.busyBatch}
        onselect={(id) => batches.select(id)} onresume={batches.resume} onretry={retryBatch} onrun={batches.openRun} />
      {#if batchState.loadingRun}
        <p role="status">Opening run details…</p>
      {:else if batchState.childRun}
        <section class="run-detail-card" aria-label="Selected run details">
          <button class="link-button" onclick={batches.closeRun}>Close run details</button>
          <RunActivity run={batchState.childRun} files={batchState.childFiles} open
            ontoggle={batches.closeRun} />
        </section>
      {/if}
      <RunHistory runs={model.runs} onselect={(run) => batches.openRun(run.id)} />
    </div>
  {:else}
  <section class="page-heading" aria-label="Report controls">
    <div>
      <p class="eyebrow">REPORT WORKFLOW</p>
      <div class="report-title-row">
        <h1 id="report-title">{title(model.reportId)}</h1>
        <span id="report-location" class="count-tag" title={model.reportPath}>{title(model.reportLocation)} report</span>
      </div>
      <p class="description">From source workbook to finished report, one step at a time.</p>
    </div>
    <div class="heading-actions">
      <button id="report-output-settings" class="button secondary" disabled={!model.config || workbench.busy} onclick={() => { reportOutputOpen = true; }}>
        <Icon name="folder" size={16} />Output settings
      </button>
      <button id="duplicate" class="button secondary" disabled={!model.config || workbench.busy} onclick={duplicate}>
        <Icon name="copy" size={16} />{model.reportLocation === 'shared' ? 'Save local copy' : 'Save a copy'}
      </button>
      <button id="save" class="button secondary" disabled={!model.config || workbench.busy} onclick={workbench.save}>
        <Icon name="save" size={16} />{model.working ? 'Working…' : `Save ${model.reportLocation} report`}
      </button>
      <button id="run" class="button primary" disabled={!model.config || workbench.busy} onclick={workbench.run}>
        <Icon name="play" size={16} />{workbench.activeRun ? 'Running…' : 'Run report'}
      </button>
    </div>
  </section>

  <div class="view-bar">
    <div class="tabs" role="tablist" aria-label="Report views">
      {#each [['workflow', 'Workflow', 'workflow'], ['assets', 'Assets', 'layers'], ['runs', 'Runs', 'history']] as [view, label, icon]}
        <button
          id={`tab-${view}`}
          class="tab"
          class:active={model.view === view}
          role="tab"
          aria-selected={model.view === view}
          onclick={() => { model.view = view; }}
        >
          <Icon name={icon} size={16} />{label}
          {#if view === 'assets'}<span class="count-tag">{workbench.nodes.length}</span>{/if}
        </button>
      {/each}
    </div>
    <label class="month-picker">
      <span>Report period</span>
      <input
        id="month"
        type="month"
        min="2026-10"
        value={model.month}
        disabled={model.working}
        aria-label="Report period"
        onchange={(event) => workbench.selectMonth(event.currentTarget.value)}
      />
    </label>
  </div>

  {#if model.notice}
    <div id="notice" class="notice" class:info={model.noticeKind === 'info'} role="status" aria-live="polite">
      {model.notice}
      {#if model.conflict}
        <div class="conflict-actions">
          <button id="reload-report" class="button small secondary" disabled={workbench.busy} onclick={workbench.reload}>Reload report</button>
          <button id="save-local-copy" class="button small secondary" disabled={workbench.busy} onclick={() => workbench.copyReport('local')}>Save local copy</button>
        </div>
      {/if}
    </div>
  {/if}

  <div class="summary-bar">
    <div>
      <Icon name="workflow" size={16} />
      <strong>{workbench.nodes.length}</strong><span>nodes</span>
      <span class="summary-separator"></span>
      <strong>{workbench.edges.length}</strong><span>connections</span>
    </div>
    <div class="latest-run">
      {#if latest}
        <span>Latest run</span><StatusBadge status={latest.status} />
        {#if latest.duration}<span>· {latest.duration}s</span>{/if}
      {:else}
        No runs for this month yet
      {/if}
    </div>
    <span id="draft-state" class="draft-state" class:unsaved={model.dirty}>{model.dirty ? 'Unsaved changes' : 'All changes saved'}</span>
  </div>

  {#if model.config}
    <WorkspacePanels showSettings={model.view === 'workflow'} activityOpen={model.activityOpen}>
      {#snippet editor()}
        {#if model.view === 'workflow'}
          <WorkflowCanvas
            config={model.config}
            layout={model.layout}
            selected={model.selected}
            statuses={latest?.asset_nodes || latest?.nodes || {}}
            busy={workbench.busy}
            onselect={(id) => { model.selected = id; }}
            onmove={moveNode}
            onconnect={workbench.changeConnection}
            ondisconnect={(source, target) => workbench.changeConnection(source, target, false)}
            onadd={(type) => { model.dialog = { action: 'add', type }; }}
            onarrange={() => { model.layout = {}; workbench.changed(); }}
          />
        {:else if model.view === 'assets'}
          <AssetsView nodes={workbench.nodes} edges={workbench.edges} outputs={model.outputs}
            statuses={latest?.asset_nodes || latest?.nodes || {}} month={model.month}
            workspacePath={model.workspace?.path} onfeedback={workbench.toast} />
        {:else}
          <RunHistory runs={model.runs} reportId={model.reportId} location={model.reportLocation} selectedRun={model.selectedRun} onselect={workbench.selectRun} />
        {/if}
      {/snippet}
      {#snippet settings()}
        <NodeSettings
          node={selectedNode}
          config={model.config}
          sql={model.sql}
          invalidValues={model.invalidValues}
          busy={workbench.busy}
          month={model.month}
          location={model.reportLocation}
          bindingDraft={workbench.bindingDrafts.get(selectedNode?.settings)}
          onbindings={workbench.updateBindings}
          onfield={workbench.updateField}
          onsql={updateSql}
          ondependency={workbench.changeConnection}
          onrename={workbench.rename}
          onremove={workbench.remove}
          onrun={workbench.runAsset}
        />
      {/snippet}
      {#snippet activity()}
        <RunActivity
          run={workbench.displayRun}
          files={workbench.activityFiles}
          open={model.activityOpen}
          activeRun={workbench.activeRun}
          canceling={model.canceling}
          oncancel={workbench.cancelRun}
          ontoggle={() => { model.activityOpen = !model.activityOpen; }}
        />
      {/snippet}
    </WorkspacePanels>
  {:else}
    <div class="empty-state">
      <Icon name="folder" size={30} />
      <strong>{model.working ? 'Opening your workspace…' : model.workspace ? 'Choose a report or create a new one' : 'Workspace unavailable'}</strong>
      {#if !model.working}
        {#if model.workspace}<button class="button primary" disabled={workbench.busy} onclick={workbench.createReport}>Create report</button>{/if}
        <button class="button secondary" onclick={workbench.init}>Try again</button>
      {/if}
    </div>
  {/if}
  {/if}

  <footer class="page-footer"><span>Output: {model.config?.output_storage?.root || (!model.config?.output_storage && model.config?.storage_path) || model.workspace?.report_settings?.output_root || model.workspace?.report_settings?.default_output_root || 'Inside your sandbox: output'}</span><span>No schedules · Run when you’re ready</span></footer>
</main>

{#if model.toast}<div class="toast" role="status" aria-live="polite">{model.toast}</div>{/if}
{#if model.dialog}
  <NameDialog
    request={model.dialog}
    reportId={model.reportId}
    existingNames={workbench.nodes.filter((node) => model.dialog.action !== 'rename' || node.id !== model.dialog.nodeId).map((node) => node.name)}
    existingModelNames={model.dialog.action === 'add' && model.dialog.type === 'dbt_table' ? defaultDbtModelNames : []}
    reportNames={model.workspace?.reports || []}
    sharedAvailable={Boolean(model.workspace?.report_settings?.shared_reports_path)}
    onsubmit={workbench.submitName}
    oncancel={() => { model.dialog = null; }}
  />
{/if}
{#if model.foldersOpen}
  <ReportFolders
    settings={model.workspace?.report_settings}
    reportId={model.reportId}
    month={model.month}
    location={model.reportLocation}
    outputFilename={Object.values(model.config?.steps || {}).find((step) => step.type === 'excel_report')?.output_filename}
    busy={model.working}
    error={model.notice}
    onsubmit={workbench.configureFolders}
    oncancel={() => { model.foldersOpen = false; }}
  />
{/if}
{#if reportOutputOpen && model.config}
  {#key model.config}
    <ReportOutputSettings
      storage={model.config.output_storage}
      defaults={model.workspace?.report_settings}
      reportId={model.reportId}
      month={model.month}
      location={model.reportLocation}
      filename={Object.values(model.config.steps).find((step) => step.type === 'excel_report')?.output_filename}
      writable={model.reportWritable}
      legacyPath={model.config.storage_path}
      onapply={(storage) => {
        if (Object.keys(storage).length || model.config.storage_path) model.config.output_storage = storage;
        else delete model.config.output_storage;
        reportOutputOpen = false;
        workbench.changed();
      }}
      oncancel={() => { reportOutputOpen = false; }}
    />
  {/key}
{/if}

<style>
  .workspace-card { margin-top: 28px; }
  .workspace-history { display: grid; gap: 18px; margin-top: 28px; }
  .workspace-history h1 { margin: 0; font-size: 30px; }
  .batch-review-list { display: grid; gap: 12px; padding: 0 20px; margin: 20px 0; list-style: none; }
  .batch-review-list li { display: flex; align-items: center; gap: 10px; font-size: 14px; overflow-wrap: anywhere; }
  .batch-actions { display: flex; flex-wrap: wrap; gap: 10px; padding: 14px 20px; border-top: 1px solid var(--border); }
  .run-detail-card { padding: 12px; }

  main {
    margin-left: var(--sidebar-width);
    padding: 0 34px 18px;
    max-width: 2200px;
  }

  .topbar {
    display: flex;
    align-items: center;
    justify-content: space-between;
    height: 69px;
    border-bottom: 1px solid var(--border);
    color: var(--muted);
    font-size: 12px;
  }

  .topbar > div {
    display: flex;
    align-items: center;
    gap: 12px;
  }

  .topbar strong {
    color: var(--text);
    font-weight: 500;
  }

  .divider {
    opacity: .5;
  }

  .prototype-tag {
    padding: 6px 9px;
    border: 1px solid var(--border);
    border-radius: 5px;
    font-size: 10px;
    letter-spacing: 1.1px;
  }

  .page-heading {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 18px;
    padding: 30px 0 28px;
  }

  .eyebrow {
    margin: 0 0 10px;
    color: var(--muted);
    font-size: 11px;
    letter-spacing: 1.5px;
  }

  h1 {
    margin: 0 0 10px;
    font-size: 30px;
    font-weight: 650;
    letter-spacing: -.8px;
  }

  .report-title-row { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; margin-bottom: 10px; }
  .report-title-row h1 { margin-bottom: 0; }
  .conflict-actions { display: flex; gap: 8px; margin-top: 10px; }

  .description {
    margin: 0;
    color: var(--muted);
    font-size: 14px;
    line-height: 1.6;
  }

  .heading-actions {
    display: flex;
    gap: 9px;
  }

  .view-bar {
    display: flex;
    justify-content: space-between;
    align-items: center;
    gap: 12px;
    min-height: 55px;
    border-bottom: 1px solid var(--border);
  }

  .tabs {
    display: flex;
    align-self: stretch;
    gap: 24px;
  }

  .tab {
    display: flex;
    align-items: center;
    gap: 8px;
    padding: 0 1px;
    border: 0;
    border-bottom: 2px solid transparent;
    background: none;
    color: var(--muted);
    font-size: 14px;
  }

  .tab.active {
    color: var(--accent);
    border-bottom-color: var(--accent);
  }

  .month-picker {
    display: flex;
    align-items: center;
    gap: 10px;
    color: var(--muted);
    font-size: 12px;
  }

  .month-picker input {
    width: 165px;
    padding: 7px 9px;
    border: 1px solid var(--border);
    border-radius: 5px;
    background: var(--surface);
    color: var(--text);
    font-size: 14px;
  }

  .summary-bar {
    display: flex;
    align-items: center;
    gap: 22px;
    padding: 19px 0;
    color: var(--muted);
    font-size: 12px;
  }

  .summary-bar > div {
    display: flex;
    align-items: center;
    gap: 7px;
  }

  .summary-bar strong {
    color: var(--text);
    font-weight: 550;
  }

  .summary-separator {
    height: 13px;
    width: 1px;
    background: var(--border);
    margin: 0 7px;
  }

  .draft-state {
    margin-left: auto;
  }

  .unsaved {
    color: var(--warning);
  }

  .page-footer {
    display: flex;
    justify-content: space-between;
    gap: 16px;
    padding: 20px 0 5px;
    color: var(--muted);
    font-size: 11px;
  }

  .toast {
    position: fixed;
    bottom: 25px;
    left: calc(50% + var(--sidebar-width) / 2);
    transform: translateX(-50%);
    z-index: 30;
    max-width: 80vw;
    padding: 13px 20px;
    border: 1px solid var(--border);
    border-radius: 7px;
    background: var(--surface-raised);
    color: var(--accent);
    box-shadow: var(--shadow);
    font-size: 14px;
  }

  @media (min-width: 1650px) {
    main {
      padding-left: 44px;
      padding-right: 44px;
    }
  }

  @media (max-width: 1200px) {
    .page-heading {
      flex-wrap: wrap;
    }
    .latest-run {
      display: none !important;
    }
  }

  @media (max-width: 820px) {
    main {
      padding: 0 16px 16px;
    }
    .month-picker > span {
      display: none;
    }
    .tabs {
      gap: 15px;
    }
    .summary-bar {
      gap: 10px;
      font-size: 11px;
    }
  }

  @media (max-width: 600px) {
    .page-heading {
      padding: 24px 0;
    }
    .heading-actions {
      flex-wrap: wrap;
    }
    .month-picker input {
      width: 142px;
    }
    .tab {
      gap: 5px;
      font-size: 12px;
    }
    .tabs {
      gap: 10px;
    }
    .page-footer span:last-child {
      display: none;
    }
  }
</style>
