import { nodeTypes } from './types.mjs';
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { JSDOM, VirtualConsole } from 'jsdom';

const output = new URL('../dist/workbench/browser/', import.meta.url);
const html = readFileSync(new URL('index.html', output), 'utf8');
const scripts = [...html.matchAll(/<script[^>]+src="([^"]+)"[^>]+type="module"/g)];
const bundles = scripts.map(([, src]) => readFileSync(new URL(src, output), 'utf8'));
const stylesheet = html.match(/href="([^"]+\.css)"/)[1];
const css = readFileSync(new URL(stylesheet, output), 'utf8');

function fixture() {
  return {
    configuration: {
      schema_version: '0.1',
      report_id: 'monthly_sales',
      storage_path: null,
      sources: { sales_pack: { path: 'source.xlsx' } },
      steps: {
        raw: { type: 'excel_table', source: 'sales_pack', sheet: 'Sales', columns: ['region', 'sales'], target_table: 'inputs.sales' },
        products: { type: 'excel_table', source: 'sales_pack', sheet: 'Sales', columns: ['sku'], target_table: 'inputs.products' },
        targets: { type: 'excel_table', source: 'sales_pack', sheet: 'Sales', columns: ['target'], target_table: 'inputs.targets' },
        summary: { type: 'dbt_table', depends_on: ['raw'], dbt_model: 'summary' },
        report: { type: 'excel_report', depends_on: ['summary'], template_path: 'template.xlsx', output_filename: 'monthly_sales.xlsx' },
      },
    },
    sql: { summary: 'select * from inputs.sales' },
    layout: {},
  };
}

const tick = () => new Promise((resolve) => setTimeout(resolve, 10));
async function waitFor(check) {
  for (let attempt = 0; attempt < 100; attempt++) {
    if (check()) return;
    await tick();
  }
  assert.fail('UI did not reach the expected state');
}

async function openApp(savedTheme, panelPreferences, viewport = { width: 1000, height: 700 }, options = {}) {
  const errors = [];
  const virtualConsole = new VirtualConsole();
  virtualConsole.on('jsdomError', (error) => errors.push(error));
  virtualConsole.on('error', (...args) => errors.push(...args));
  const dom = new JSDOM(html, {
    url: 'http://127.0.0.1:8765',
    runScripts: 'outside-only',
    pretendToBeVisual: true,
    virtualConsole,
  });
  const window = dom.window;
  // October is the last completed month for the sample reports.
  window.Date = class extends window.Date {
    constructor(...args) {
      if (args.length) super(...args);
      else super(2026, 10, 15);
    }
  };
  const document = window.document;
  if (options.logScrollHeight) {
    const inheritedScrollHeight = Object.getOwnPropertyDescriptor(window.Element.prototype, 'scrollHeight');
    Object.defineProperty(window.HTMLElement.prototype, 'scrollHeight', {
      get() { return this.id === 'run-logs'
        ? (this.textContent.includes('Sample log line') ? options.logScrollHeight : 0)
        : inheritedScrollHeight.get.call(this); },
    });
  }
  const originalBounds = window.HTMLElement.prototype.getBoundingClientRect;
  window.HTMLElement.prototype.getBoundingClientRect = function () {
    return this.id === 'workbench-panels' ? viewport : originalBounds.call(this);
  };
  const style = document.createElement('style');
  style.textContent = css;
  document.head.append(style);
  const calls = [];
  const timers = [];
  let resizePanels;
  if (options.observePanelSize) {
    window.ResizeObserver = class {
      constructor(callback) { this.callback = callback; }
      observe(element) {
        if (element.id === 'workbench-panels') resizePanels = () => this.callback([], this);
      }
      disconnect() {}
    };
  }
  const reports = new Map();
  for (const location of ['local', 'shared']) {
    reports.set(`${location}/monthly_sales`, {
      ...fixture(), location, revision: `${location}-1`, path: `/${location}/monthly_sales`,
    });
  }
  for (const id of options.extraReports || []) {
    const extra = fixture();
    extra.configuration.report_id = id;
    reports.set(`local/${id}`, { ...extra, location: 'local', revision: 'extra-1', path: `/local/${id}` });
  }
  if (options.emptyReports) reports.clear();
  let report = reports.get('local/monthly_sales');
  if (options.checks) {
    report.configuration.checks = options.checks;
    report.inferred_check_inputs = options.inferredCheckInputs;
  }
  if (options.extraSteps) Object.assign(report.configuration.steps, options.extraSteps);
  if (options.mailSources) Object.assign(report.configuration.sources, options.mailSources);
  if (options.periodType) report.configuration.period_type = options.periodType;
  if (options.variants) report.configuration.variants = options.variants;
  if (options.directSourcePath) {
    report.configuration.steps.raw.source_path = options.directSourcePath;
    delete report.configuration.steps.raw.source;
  }
  if (options.templatedColumnTypes) report.configuration.steps.raw.column_types = options.templatedColumnTypes;
  if (options.legacyValue) {
    const raw = report.configuration.steps.raw;
    delete raw.columns;
    raw.single_value = { anchor: 'Total', occurrence: 2 };
    raw.column_types = { value: 'DOUBLE' };
  }
  if (options.importColumns) report.configuration.steps.raw.columns = options.importColumns;
  if (options.steps) Object.assign(report.configuration.steps, options.steps);
  if (options.extraction) {
    delete report.configuration.steps.raw.columns;
    Object.assign(report.configuration.steps.raw, options.extraction);
  }
  if (options.unavailableAddon) {
    report.configuration.steps.summary = {
      type: 'workplace_transform', depends_on: ['raw'], operation: 'saved operation',
    };
  }
  const addons = options.addons || [];
  const addonsDigest = options.addonsDigest ?? null;
  const blocked = options.blocked || [];
  const failInitialReport = options.failInitialReport;
  const failSharedSave = options.conflictOnSave;
  const blockUpstream = options.upstreamError;
  const buildId = options.buildId || 'development';
  const outputFiles = options.outputFiles || [];
  const historyFiles = options.historyFiles || [];
  let executionSettings = { max_concurrent_runs: 3, max_concurrent_outlook: 1 };
  let settings = {
    shared_reports_path: options.shared ? '/team/reports' : null,
    local_reports_path: '/sandbox/reports',
    default_location: options.shared ? 'shared' : 'local',
    output_root: null,
    output_template: '{report}/{period}/{stage}',
    default_output_root: '/sandbox/output',
  };
  let runs = [];
  const batches = options.batches || [];
  let loseBatchResponse = options.loseBatchResponse;
  let delayRuns = false;
  let releaseRuns;
  window.structuredClone = structuredClone;
  window.confirm = () => true;
  window.document.elementFromPoint = () => null;
  window.HTMLDialogElement.prototype.showModal = function () { this.open = true; };
  window.HTMLDialogElement.prototype.close = function () { this.open = false; };
  window.setInterval = (callback) => { timers.push(callback); return timers.length; };
  if (savedTheme) window.localStorage.setItem('workbench-theme', savedTheme);
  if (panelPreferences) window.localStorage.setItem('workbench-panels', JSON.stringify(panelPreferences));
  window.fetch = async (url, options = {}) => {
    calls.push({ url, options });
    let result;
    const query = new URL(url, 'http://localhost').searchParams;
    const location = query.get('location') || 'local';
    const reportId = query.get('report') || 'monthly_sales';
    if (url === '/api/output-files/report/open' && options.method === 'POST') {
      return { ok: false, status: 404, json: async () => ({ error: 'The workbook is unavailable.' }) };
    }
    if (url === '/api/workspace') {
      const entries = [...reports.entries()]
        .filter(([key]) => settings.shared_reports_path || key.startsWith('local/'))
        .map(([key, value]) => ({ id: value.configuration.report_id, location: key.split('/')[0], steps: Object.keys(value.configuration.steps).length, period_type: value.configuration.period_type, variants: value.configuration.variants }));
      entries.sort((a, b) => Number(b.location === settings.default_location) - Number(a.location === settings.default_location));
      entries.unshift(...blocked);
      result = { name: 'analyst-sandbox', path: '/sandbox', reports: entries, report_settings: settings, execution_settings: executionSettings, warnings: [], build_id: buildId, node_types: nodeTypes(addons), addons, addons_digest: addonsDigest };
    } else if (url.startsWith('/api/report/definition?')) {
      result = {
        path: `/sandbox/reports/`+reportId+'/defs.yaml', text: 'attributes: [', truncated: false,
        compatibility: blocked.find((entry) => entry.id === reportId).compatibility,
      };
    } else if (url === '/api/checks/dependencies') {
      const { checks } = JSON.parse(options.body);
      result = { inferred_check_inputs: {}, check_errors: {} };
      for (const [key, sql] of Object.entries(checks)) {
        if (sql.includes('inputs.missing')) result.check_errors[key] = 'Unknown report table inputs.missing';
        else result.inferred_check_inputs[key] = sql.includes('inputs.targets') ? ['targets'] : [];
      }
    } else if (url === '/api/email-tables') {
      const range = JSON.parse(options.body);
      const grouped = range.header_row === 1 && range.header_row_end === 2;
      result = [{ position: 3, headers: grouped ? ['A_qty','B_qty'] : ['Region','Sales'], row_count: 14,
        sample: [['<img src=x>', '42']], occurrence: 2, source_rows: [['A','B'],['qty','qty'],['10','20']] }];
    } else if (url === '/api/output-preview') {
      const proposal = JSON.parse(options.body);
      if (proposal.output_template?.includes('..')) {
        return { ok: false, status: 400, json: async () => ({ error: 'Invalid folder layout' }) };
      }
      const root = proposal.report_storage?.root || proposal.output_root || '/sandbox/output';
      const template = proposal.report_storage?.layout || proposal.output_template || '{report}/{period}/{stage}';
      const relative = template.replace('{report}', proposal.report_id).replace('{period}', proposal.month).replace('{stage}', 'reports');
      const filename = proposal.month === '2026-10'
        ? proposal.output_filename.replace('{{ reporting_period.business_end:YYYY-MM-DD }}', '2026-10-30')
        : proposal.output_filename;
      result = {
        report_path: `${root}${proposal.location === 'shared' ? '/shared' : ''}/${relative}/${filename}`,
        directories: Object.fromEntries(['sources', 'inputs', 'processed', 'reports'].map(stage =>
          [stage, `${root}/${relative.replace('reports', stage)}`])),
      };
      if (proposal.delivery_folder) result.delivery_path = `${proposal.delivery_folder.replace('{period}', proposal.month)}/${filename}`;
    } else if (url === '/api/settings/execution') {
      executionSettings = JSON.parse(options.body);
      result = executionSettings;
    } else if (url === '/api/settings') {
      settings = { ...settings, ...JSON.parse(options.body) };
      result = settings;
    } else if (url.startsWith('/api/report?') && options.method === 'PUT') {
      if (location === 'shared' && failSharedSave) {
        return { ok: false, status: 409, json: async () => ({ error: 'This report changed since you opened it. Reload or save a local copy.', code: 'report_conflict' }) };
      }
      report = { ...JSON.parse(options.body), location, path: `/${location}/${reportId}`, revision: `${location}-saved` };
      reports.set(`${location}/${reportId}`, report);
      result = report;
    } else if (url.startsWith('/api/report?')) {
      if (failInitialReport && reportId === 'monthly_sales') {
        return { ok: false, status: 409, json: async () => ({ error: 'The report is locked. Try again later.' }) };
      }
      report = reports.get(`${location}/${reportId}`);
      if (!report) return { ok: false, status: 400, json: async () => ({ error: 'Report does not exist.' }) };
      result = report;
    } else if (url === '/api/reports/create') {
      const created = JSON.parse(options.body);
      const location = created.location || 'local';
      reports.set(`${location}/${created.report_id}`, {
        configuration: {
          report_id: created.report_id, storage_path: null,
          period_type: created.period_type,
          sources: { workbook: { path: 'source.xlsx' } },
          steps: {
            raw: { type: 'excel_table', source: 'workbook', sheet: 'Sheet1', columns: ['Column1'], target_table: 'inputs.data' },
            report: { type: 'excel_report', depends_on: ['raw'], template_path: 'template.xlsx', output_filename: `${created.report_id}.xlsx` },
          },
        },
        sql: {}, layout: {}, location, revision: 'created-1', path: `/${location}/${created.report_id}`,
      });
      result = { id: created.report_id, location };
    } else if (url === '/api/reports') {
      const copy = JSON.parse(options.body);
      const source = copy.draft || reports.get(`${copy.copy_from_location || 'local'}/${copy.copy_from}`);
      const cloned = structuredClone(source);
      cloned.configuration.report_id = copy.report_id;
      cloned.location = copy.location || 'local';
      cloned.revision = 'copied-1';
      cloned.path = `/${cloned.location}/${copy.report_id}`;
      reports.set(`${cloned.location}/${copy.report_id}`, cloned);
      result = { id: copy.report_id, location: cloned.location };
    } else if (url === '/api/run-batches' && options.method === 'POST') {
      const request = JSON.parse(options.body);
      result = batches.find(({ id }) => id === request.request_id);
      if (!result) {
        const items = request.reports.flatMap(({ report_id, location, variants }) => {
          const configured = reports.get(`${location}/${report_id}`).configuration.variants;
          return (variants || (configured?.length ? configured : [null])).map((variant) => ({
            report_id, location, variant, status: 'WAITING',
          }));
        });
        result = { id: request.request_id, month: request.month, created_at: new Date().toISOString(),
          status: 'QUEUED', items };
        batches.unshift(result);
      }
      if (loseBatchResponse) {
        loseBatchResponse = false;
        throw new Error('Connection lost');
      }
    } else if (url === '/api/run-batches') {
      result = batches;
    } else if (url.startsWith('/api/run-batches/') && url.endsWith('/resume')) {
      result = batches.find(({ id }) => id === url.split('/')[3]);
      result.status = 'QUEUED';
    } else if (url.startsWith('/api/run-batches/')) {
      result = batches.find(({ id }) => id === url.split('/')[3]);
    } else if (['/api/runs', '/api/runs/selection'].includes(url) && options.method === 'POST') {
      if (blockUpstream) return { ok: false, status: 409, json: async () => ({ error: 'Rerun these input assets successfully first: raw', code: 'upstream_rebuild_required', asset_ids: ['raw'] }) };
      result = { id: 'launch-one', backend: 'dagster-api', ...JSON.parse(options.body), status: 'QUEUED', created_at: new Date().toISOString() };
      if (url === '/api/runs/selection') result.resolved_asset_ids = result.asset_ids;
      result.report_location = result.location || 'local';
      runs.unshift({ ...result, nodes: {}, logs: [] });
    } else if (url.startsWith('/api/runs/') && url.endsWith('/cancel') && options.method === 'POST') {
      result = runs.find(({ id }) => id === url.split('/')[3]);
      result.status = 'CANCELING';
    } else if (url === '/api/runs/launch-one/deliveries/report/retry' && options.method === 'POST') {
      result = runs[0].deliveries[0];
      Object.assign(result, { status: 'delivered', error: null });
    } else if (url === '/api/runs') {
      const snapshot = JSON.stringify(runs);
      if (delayRuns) {
        delayRuns = false;
        await new Promise((resolve) => { releaseRuns = resolve; });
      }
      result = JSON.parse(snapshot);
    } else if (url.startsWith('/api/runs/')) {
      result = runs.find(({ id }) => id === url.split('/')[3]);
    } else if (url.startsWith('/api/outputs')) {
      result = query.get('run_id') ? historyFiles : outputFiles;
    } else {
      throw new Error(`Unexpected request: ${url}`);
    }
    return { ok: true, json: async () => window.JSON.parse(JSON.stringify(result)) };
  };
  for (const bundle of bundles) window.eval('(() => {' + bundle + '\n})()');
  const expectedNodes = report && Object.keys(report.configuration.sources || {}).length
    + Object.keys(report.configuration.steps || {}).length;
  await waitFor(() => options.failInitialReport
    ? document.querySelector('#notice')
    : options.emptyReports ? document.querySelector('#create-report')?.disabled === false
      : document.querySelectorAll('.node').length === expectedNodes).catch((error) => {
    console.error(errors, calls, document.body.textContent?.trim().slice(0, 550));
    window.close();
    throw error;
  });
  return {
    window, document, errors, calls, batches,
    get report() { return report; },
    get reports() { return reports; },
    get runs() { return runs; },
    resizePanels: () => resizePanels(),
    delayNextRuns: () => { delayRuns = true; },
    releaseRuns: () => releaseRuns(),
    get hasPendingRuns() { return Boolean(releaseRuns); },
    byId: (id) => document.getElementById(id),
    click: async (selector) => { document.querySelector(selector).click(); await tick(); },
    poll: async () => { await timers[0](); await tick(); },
    close: () => window.close(),
  };
}

const incompatibleReports = ['invalid', 'older', 'newer', 'unversioned'].map((status, index) => ({
  id: 'blocked_' + status, location: 'local', steps: 0,
  compatibility: { status, supported: '0.1', stored: [null, '0.0', '1.0', null][index], message: 'Check the definition.' },
}));

test('schema compatibility keeps broken reports out of the editor and batch selection', async () => {
  const app = await openApp(undefined, undefined, undefined, { blocked: incompatibleReports });
  try {
    assert.ok(app.byId('tab-workflow'));
    await app.click('.nav-button[title="Reports"]');
    const list = app.byId('reports-view');
    for (const status of ['Upgrade required', 'Newer Workbench required', 'Unsupported configuration', 'Invalid configuration']) {
      assert.ok(list.textContent.includes(status), status);
    }
    assert.equal(list.querySelectorAll('[data-report-select]:disabled').length, 4);
    await app.click('#select-visible-reports');
    assert.match(app.byId('review-batch').textContent, /1 report/);
    await app.click('[data-open-report="blocked_invalid"]');
    await waitFor(() => app.byId('definition-preview'));
    assert.match(app.byId('definition-preview').textContent, /attributes: \[/);
    assert.match(app.byId('definition-preview').textContent, /Check the definition/);
    assert.equal(app.byId('definition-preview').querySelectorAll('input,textarea').length, 0);
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('schema compatibility permits history and inspection when every report is blocked', async () => {
  const app = await openApp(undefined, undefined, undefined, { emptyReports: true, blocked: incompatibleReports });
  try {
    assert.ok(app.byId('reports-view'));
    assert.ok(app.byId('select-visible-reports').disabled);
    assert.ok(app.calls.some(({url}) => url === '/api/runs'));
    await app.click('[data-report="blocked_newer"]');
    await waitFor(() => app.byId('definition-preview'));
    assert.match(app.byId('definition-preview').textContent,/1\.0/);
    assert.ok(!app.calls.some(({url}) => url.startsWith('/api/report?')));
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('Reports search preserves selections across filters and opens the correct report', async () => {
  const app = await openApp(undefined, undefined, undefined, { shared: true });
  try {
    await app.click('.nav-button[title="Reports"]');
    await editInput(app, '#report-search', 'MONTHLY SALES');
    assert.equal(app.document.querySelectorAll('[data-report-select]').length, 2);
    await app.click('[data-report-select="monthly_sales"][data-location="shared"]');
    await editInput(app, '#report-location-filter', 'local', 'change');
    assert.equal(app.document.querySelectorAll('[data-report-select]').length, 1);
    await app.click('#select-visible-reports');
    assert.match(app.byId('review-batch').textContent, /2 reports/);
    await app.click('[data-open-report="monthly_sales"][data-location="local"]');
    assert.match(app.byId('report-location').textContent, /Local/);
    assert.ok(app.byId('tab-workflow'));
  } finally { app.close(); }
});

test('defaults use completed local calendar periods at boundaries', async () => {
  const { lastCompletedPeriod } = await import('../src/lib/periods.mjs');
  const december = new Date(2026, 11, 31, 23, 59);
  assert.equal(lastCompletedPeriod('monthly', december), '2026-11');
  assert.equal(lastCompletedPeriod('quarterly', december), '2026-Q3');
  assert.equal(lastCompletedPeriod('annual', december), '2025');
  const january = new Date(2027, 0, 1);
  assert.equal(lastCompletedPeriod('daily', january), '2026-12-31');
  assert.equal(lastCompletedPeriod('monthly', january), '2026-12');
  assert.equal(lastCompletedPeriod('quarterly', january), '2026-Q4');
  assert.equal(lastCompletedPeriod('annual', january), '2026');
  assert.equal(lastCompletedPeriod('quarterly', new Date(2027, 3, 1)), '2027-Q1');
  assert.equal(lastCompletedPeriod('daily', new Date(2028, 2, 1)), '2028-02-29');
});

test('changing period types uses independent defaults until a period is chosen', async () => {
  const app = await openApp();
  try {
    assert.equal(app.byId('month').value, '2026-10');
    await editInput(app, '#report-period-type', 'quarterly', 'change');
    assert.equal(app.byId('month').value, '2026-Q3');
    await editInput(app, '#report-period-type', 'annual', 'change');
    assert.equal(app.byId('month').value, '2025');
    await editInput(app, '#report-period-type', 'monthly', 'change');
    assert.equal(app.byId('month').value, '2026-10');
    await editInput(app, '#month', '2026-04', 'change');
    await editInput(app, '#report-period-type', 'quarterly', 'change');
    assert.equal(app.byId('month').value, '2026-Q2');
  } finally { app.close(); }
});

test('July periods survive conversions and batch selection', async () => {
  const { periodFor, calendarPeriodOptions } = await import('../src/lib/periods.mjs');
  assert.equal(periodFor('monthly', '2026-07-12'), '2026-07');
  assert.equal(periodFor('daily', '2026-Q3'), '2026-07-01');
  assert.equal(periodFor('quarterly', '2026-07'), '2026-Q3');
  assert.equal(periodFor('annual', '2026-Q3'), '2026');
  assert.equal(periodFor('monthly', '2026'), '2026-01');
  assert.deepEqual(calendarPeriodOptions('quarterly', new Date(2026, 6, 1)), ['2026-Q3', '2026-Q2', '2026-Q1']);
  const app = await openApp();
  try {
    assert.equal(app.byId('month').min, '2026-01');
    await app.click('.nav-button[title="Reports"]');
    await editInput(app, '#batch-period', '2026-07', 'change');
    await app.click('[data-report-select="monthly_sales"][data-location="local"]');
    assert.equal(app.byId('batch-period').value, '2026-07');
  } finally { app.close(); }
});

test('a daily report submits the selected date as its period', async () => {
  const app = await openApp(undefined, undefined, undefined, { periodType: 'daily' });
  try {
    assert.equal(app.byId('month').type, 'date');
    await editInput(app, '#month', '2026-10-03', 'change');
    await app.click('#run');
    await waitFor(() => app.calls.some(({ url, options }) => url === '/api/runs' && options.method === 'POST'));
    const { options } = app.calls.find(({ url, options }) => url === '/api/runs' && options.method === 'POST');
    assert.equal(JSON.parse(options.body).month, '2026-10-03');
  } finally { app.close(); }
});

test('the period type control shows the saved type and edits it in the report draft', async () => {
  const app = await openApp();
  try {
    const type = app.byId('report-period-type');
    assert.equal(type?.selectedOptions[0]?.textContent.trim(), 'Monthly');
    await app.click('.nav-button[title="Reports"]');
    await app.click('[data-report-select="monthly_sales"][data-location="local"]');
    await app.click('[data-open-report="monthly_sales"][data-location="local"]');
    await editInput(app, '#report-period-type', 'daily', 'change');
    assert.equal(app.byId('month').type, 'date');
    assert.equal(app.byId('month').value, '2026-11-14');
    assert.match(app.byId('draft-state').textContent, /unsaved/i);
    assert.equal(app.report.configuration.period_type, undefined);

    await app.click('#save');
    await waitFor(() => app.report.configuration.period_type === 'daily');
    assert.equal(app.byId('report-period-type').selectedOptions[0].textContent.trim(), 'Daily');
    assert.match(app.byId('draft-state').textContent, /all changes saved/i);
    await app.click('.nav-button[title="Reports"]');
    assert.equal(app.byId('batch-period').type, 'date');
    assert.equal(app.byId('batch-period').value, '2026-11-14');
  } finally { app.close(); }
});

test('Create report persists a quarterly choice and opens the quarter picker', async () => {
  const app = await openApp();
  try {
    await app.click('#create-report');
    await editInput(app, '#new-name', 'quarterly_summary', 'input');
    await editInput(app, '#create-report-period-type', 'quarterly', 'change');
    await app.click('#name-form button[type="submit"]');
    await waitFor(() => app.reports.has('local/quarterly_summary'));
    assert.equal(app.reports.get('local/quarterly_summary').configuration.period_type, 'quarterly');
    await waitFor(() => app.byId('month')?.tagName === 'SELECT');
    assert.equal(app.byId('month').value, '2026-Q3');
    await editInput(app, '#month', '2026-Q4', 'change');
    assert.equal(app.byId('month').value, '2026-Q4');
  } finally { app.close(); }
});

test('selects one variant and period and scopes the current file list', async () => {
  const app = await openApp(undefined, undefined, undefined, { variants: ['A', 'B'] });
  try {
    assert.match(app.byId('run').textContent, /Run all 2 variants/);
    assert.equal(app.byId('run-variant').value, '');
    const pickerStyle = (id) => {
      const input = app.byId(id);
      const field = app.window.getComputedStyle(input);
      const label = app.window.getComputedStyle(input.closest('label'));
      return [field.width, field.padding, field.borderRadius, field.fontSize, label.fontSize, label.gap];
    };
    const periodStyle = pickerStyle('month');
    assert.equal(periodStyle[0], '165px');
    assert.deepEqual(pickerStyle('run-variant'), periodStyle);
    assert.deepEqual(pickerStyle('view-variant'), periodStyle);
    await editInput(app, '#view-variant', 'B', 'change');
    assert.equal(app.byId('run-variant').value, '');
    assert.ok(app.calls.some(({ url }) => url.startsWith('/api/outputs?') && url.includes('variant=B')));
    await editInput(app, '#run-variant', 'B', 'change');
    assert.match(app.byId('run').textContent, /Run variant B/);
    await app.click('#run');
    const launch = app.calls.find(({ url, options }) => url === '/api/runs' && options.method === 'POST');
    assert.equal(JSON.parse(launch.options.body).variant, 'B');
    assert.equal(JSON.parse(launch.options.body).month, '2026-10');
  } finally { app.close(); }
});

test('retrying a blocked report from history opens its definition instead of batch review', async () => {
  const app = await openApp(undefined, undefined, undefined, { variants: ['A', 'B'], blocked: incompatibleReports });
  try {
    await app.click('#run');
    const [batch] = app.batches;
    batch.status = 'COMPLETE';
    for (const item of batch.items) {
      item.report_id = 'blocked_older';
      item.status = 'FAILURE';
    }
    await app.poll();
    await app.click('#retry-batch');
    await waitFor(() => app.byId('definition-preview'));
    assert.equal(app.byId('submit-batch'), null);
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('canceling a batch variant targets its launch and leaves the other variant running', async () => {
  const app = await openApp(undefined, undefined, undefined, { variants: ['A', 'B'] });
  try {
    await app.click('#run');
    const [batch] = app.batches;
    batch.status = 'RUNNING';
    for (const item of batch.items) {
      Object.assign(item, { launch_id: `launch-${item.variant}`, status: 'RUNNING', snapshot_id: 'saved' });
      app.runs.push({ ...item, id: item.launch_id, batch_id: batch.id, backend: 'dagster-api',
        month: batch.month, created_at: batch.created_at, nodes: {}, logs: [] });
    }
    await app.poll();
    await app.click('#batch-details button[aria-label*="variant B"]');
    assert.deepEqual(app.runs.map(run => run.status), ['RUNNING', 'CANCELING']);
    assert.equal(app.calls.filter(({ url }) => url.endsWith('/cancel')).length, 1);
    assert.equal(app.document.querySelector('#batch-details button[aria-label*="variant B"]').disabled, true);
    assert.equal(app.document.querySelector('#batch-details button[aria-label*="variant A"]').disabled, false);
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('shared preparation cancellation targets only the shared launch', async () => {
  const app = await openApp(undefined, undefined, undefined, { variants: ['A', 'B'] });
  try {
    await app.click('#run');
    const [batch] = app.batches;
    const prep = { report_id: 'monthly_sales', location: 'local', status: 'RUNNING',
      launch_id: 'shared', snapshot_id: 'saved', variant: '_shared' };
    batch.preparations = [prep];
    app.runs.push({ ...prep, id: 'shared', batch_id: batch.id, backend: 'dagster-api',
      month: batch.month, created_at: batch.created_at, nodes: {}, logs: [] });
    await app.poll();
    const button = '#batch-details .shared-preparation button';
    assert.match(app.document.querySelector(button).textContent, /all variants/);
    await app.click(button);
    assert.equal(app.document.querySelector(button).disabled, true);
    assert.equal(app.runs[0].status, 'CANCELING');
    assert.deepEqual(batch.items.map(row => row.status), ['WAITING', 'WAITING']);
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('batch history distinguishes run capacity, Outlook waits and shared work across polls', async () => {
  const app = await openApp(undefined, undefined, undefined, { variants: ['A', 'B', 'C'] });
  try {
    await app.click('#run');
    const [batch] = app.batches;
    const prep = { report_id: 'monthly_sales', location: 'local', status: 'RUNNING',
      launch_id: 'prep', refresh_shared: true, wait_reason: 'outlook' };
    Object.assign(batch, { status: 'RUNNING', preparations: [prep],
      execution_settings: { max_concurrent_runs: 2, max_concurrent_outlook: 1 },
      run_slots: { occupied: 1, limit: 2 } });
    for (const row of batch.items) row.wait_reason = 'preparation';
    await app.poll();
    const details = app.byId('batch-details');
    const rows = () => [...details.querySelectorAll('tbody tr')].map(row => row.textContent);
    assert.match(details.textContent, /3 total/);
    assert.match(details.textContent, /1 of 2 run slots occupied/);
    assert.match(details.querySelector('.shared-preparation').textContent, /Refreshing shared assets.*Waiting for Outlook/s);
    assert.ok(rows().every(text => text.includes('Waiting for shared assets')));
    Object.assign(prep, { status: 'SUCCESS', launch_id: null, wait_reason: null });
    batch.run_slots.occupied = 2;
    Object.assign(batch.items[0], { status: 'RUNNING', wait_reason: 'outlook', launch_id: 'a',
      snapshot_id: 's', reused_shared: ['raw'] });
    Object.assign(batch.items[1], { status: 'RUNNING', wait_reason: null });
    batch.items[2].wait_reason = 'capacity';
    await app.poll();
    assert.match(details.textContent, /2 of 2 run slots occupied/);
    assert.match(details.textContent, /Shared assets reused/);
    assert.match(rows()[0], /Waiting for Outlook.*1 shared asset reused.*Cancel run/s);
    assert.match(rows()[1], /Running/);
    assert.match(rows()[2], /Waiting for a run slot/);
    assert.equal(details.querySelectorAll('tbody tr').length, 3);
    batch.status = 'PAUSED';
    batch.items[0].wait_reason = null;
    batch.items[2].wait_reason = 'paused';
    await app.poll();
    assert.doesNotMatch(details.textContent, /Waiting for Outlook/);
    assert.match(rows()[2], /Waiting to resume/);
    assert.match(details.textContent, /2 of 2 run slots occupied/);
    batch.status = 'COMPLETE';
    batch.run_slots.occupied = 0;
    for (const item of batch.items) Object.assign(item, { status: 'SUCCESS', wait_reason: null });
    batch.items[1].status = 'CANCELED';
    await app.poll();
    assert.match(details.textContent, /2 succeeded.*1 canceled/);
    assert.equal(app.byId('retry-batch'), null);
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('batch history shows a shared failure once and retries only the blocked accounts', async () => {
  const app = await openApp(undefined, undefined, undefined, { variants: ['A', 'B'] });
  try {
    await app.click('#run');
    const [batch] = app.batches;
    const prep = { report_id: 'monthly_sales', location: 'local', status: 'RUNNING', launch_id: 'shared' };
    batch.preparations = [prep];
    await app.poll();
    const details = app.byId('batch-details');
    assert.match(details.textContent, /Preparing shared assets/);
    assert.match(details.textContent, /2 total/);
    prep.status = 'FAILURE';
    prep.error = 'Shared workbook is missing';
    batch.status = 'COMPLETE';
    for (const item of batch.items) Object.assign(item, { status: 'FAILURE', blocked_by_shared: true });
    await app.poll();
    assert.equal(details.textContent.match(/Shared workbook is missing/g)?.length, 1);
    assert.equal(details.textContent.match(/Blocked by shared assets/g)?.length, 2);
    assert.match(details.textContent, /View shared run/);
    await app.click('#retry-batch');
    await app.click('#submit-batch');
    const retry = app.calls.filter(call => call.url === '/api/run-batches' && call.options.method === 'POST').at(-1);
    assert.deepEqual(JSON.parse(retry.options.body).reports[0].variants, ['A', 'B']);
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('queues all variants by default and retries only the failed variant', async () => {
  const app = await openApp(undefined, undefined, undefined, { variants: ['A', 'B', 'C'] });
  try {
    await app.click('#run');
    const requests = () => app.calls.filter(({ url, options }) => url === '/api/run-batches' && options.method === 'POST')
      .map(({ options }) => JSON.parse(options.body));
    assert.deepEqual(requests()[0].reports, [{ report_id: 'monthly_sales', location: 'local' }]);
    const [batch] = app.batches;
    assert.deepEqual(batch.items.map((item) => item.variant), ['A', 'B', 'C']);
    batch.status = 'COMPLETE';
    for (const item of batch.items) item.status = item.variant === 'B' ? 'FAILURE' : 'SUCCESS';
    await app.poll();
    assert.match(app.byId('batch-details').textContent, /Completed with failures/);
    await app.click('#retry-batch');
    assert.match(app.byId('submit-batch').textContent, /Run 1 variant/);
    await app.click('#submit-batch');
    assert.deepEqual(requests()[1].reports, [{ report_id: 'monthly_sales', location: 'local', variants: ['B'] }]);
  } finally { app.close(); }
});

test('adds and removes individual variant keys and saves the ordered list', async () => {
  const app = await openApp();
  try {
    assert.equal(app.byId('run-variant'), null);
    assert.match(app.byId('run').textContent, /Run report/);
    await app.click('.variant-settings summary');
    assert.equal(app.byId('add-variant').disabled, true);
    const add = async (key) => {
      await editInput(app, '#variant-key', key);
      await app.click('#add-variant');
    };
    await add('A');
    assert.equal(app.byId('variant-key').value, '');
    await add('a');
    assert.match(app.byId('variant-key-error').textContent, /already exists/);
    assert.equal(app.byId('variant-key').value, 'a');
    await add('B');
    assert.equal(app.byId('variant-key-error'), null);
    await add('C');
    await editInput(app, '#run-variant', 'B', 'change');
    assert.equal(app.document.querySelector('[aria-label="Remove variant B"]').textContent.trim(), '×');
    await app.click('[aria-label="Remove variant B"]');
    assert.equal(app.byId('run-variant').value, '');
    assert.equal(app.byId('view-variant').value, 'A');
    assert.equal(app.document.activeElement.id, 'variant-key');
    await app.click('#save');
    assert.deepEqual(app.report.configuration.variants, ['A', 'C']);
    await app.click('[aria-label="Remove variant A"]');
    await app.click('[aria-label="Remove variant C"]');
    await app.click('#save');
    assert.equal(app.report.configuration.variants, undefined);
    assert.equal(app.byId('run-variant'), null);
  } finally { app.close(); }
});

test('batch review uses the selected period type and rejects mixed periods', async () => {
  const app = await openApp(undefined, undefined, undefined, { periodType: 'annual', extraReports: ['other'] });
  try {
    await app.click('.nav-button[title="Reports"]');
    await app.click('[data-report-select="monthly_sales"][data-location="local"]');
    assert.equal(app.byId('batch-period').tagName, 'SELECT');
    assert.equal(app.byId('batch-period').value, '2025');
    assert.equal(app.byId('review-batch').disabled, false);
    await app.click('[data-report-select="other"][data-location="local"]');
    assert.equal(app.byId('review-batch').disabled, true);
    assert.match(app.byId('batch-mixed-periods').textContent, /same reporting period type/);
  } finally { app.close(); }
});

async function editInput(app, selector, value, event = 'input') {
  const input = app.document.querySelector(selector);
  input.value = value;
  input.dispatchEvent(new app.window.Event(event, { bubbles: true }));
  await tick();
}

function assetRow(app, name) {
  return [...app.document.querySelectorAll('#assets-view tbody tr')]
    .find((row) => row.querySelector('.table-node strong').textContent === name);
}

test('batch review submits five reports once across filters and retries only failures', async () => {
  const app = await openApp(undefined, undefined, undefined, {
    shared: true, extraReports: ['invoices', 'year_end', 'tax'], loseBatchResponse: true,
  });
  try {
    await app.click('.nav-button[title="Reports"]');
    await editInput(app, '#report-location-filter', 'local', 'change');
    await app.click('#select-visible-reports');
    await editInput(app, '#report-location-filter', 'shared', 'change');
    await app.click('#select-visible-reports');
    await editInput(app, '#batch-period', '2026-12', 'change');
    await app.click('#review-batch');
    assert.match(app.byId('submit-batch').textContent, /Run 5 reports/);
    await app.click('#submit-batch');
    assert.match(app.byId('batch-submit-error').textContent, /Connection lost/);
    await app.click('#submit-batch');
    const posts = () => app.calls.filter(({ url, options }) => url === '/api/run-batches' && options.method === 'POST')
      .map(({ options }) => JSON.parse(options.body));
    assert.deepEqual(posts()[0], posts()[1]);
    assert.equal(app.batches.length, 1);
    assert.equal(posts()[0].month, '2026-12');
    assert.deepEqual(posts()[0].reports.map(({ report_id, location }) => `${location}/${report_id}`).sort(),
      ['local/invoices', 'local/monthly_sales', 'local/tax', 'local/year_end', 'shared/monthly_sales']);
    const [first] = app.batches;
    first.status = 'COMPLETE';
    for (const item of first.items) item.status = item.report_id === 'tax' ? 'FAILURE' : 'SUCCESS';
    await app.poll();
    assert.match(app.byId('batch-details').textContent, /4 succeeded/i);
    await app.click('#retry-batch');
    assert.match(app.byId('submit-batch').textContent, /Run 1 report/);
    await app.click('#submit-batch');
    assert.deepEqual(posts()[2].reports, [{ report_id: 'tax', location: 'local', variants: [null] }]);
    assert.equal(app.batches.length, 2);
  } finally { app.close(); }
});

test('a batch refuses the selected dirty report and offers to resume interrupted work', async () => {
  const paused = { id: 'batch-a', month: '2026-11', status: 'PAUSED', created_at: '2026-11-30T00:00:00Z',
    items: [{ report_id: 'monthly_sales', location: 'local', status: 'WAITING' }] };
  const app = await openApp(undefined, undefined, undefined, { batches: [paused] });
  try {
    await editSetting(app, 'sheet', 'Changed', 'input');
    await app.click('.nav-button[title="Reports"]');
    await app.click('[data-report-select="monthly_sales"][data-location="local"]');
    assert.equal(app.byId('review-batch').disabled, true);
    assert.match(app.document.querySelector('#reports-view').textContent, /unsaved/i);
    await app.click('.nav-button[title="Run history"]');
    await app.click('#resume-batch');
    assert.equal(paused.status, 'QUEUED');
  } finally { app.close(); }
});

test('Create report opens an independent starter without copying the selected draft', async () => {
  const app = await openApp();
  try {
    await app.click('[aria-label="Configure summary"]');
    const sql = app.byId('model-sql');
    sql.value = 'select 999 as experiment';
    sql.dispatchEvent(new app.window.Event('input', { bubbles: true }));
    await app.click('#create-report');
    assert.match(app.byId('name-dialog').textContent, /Create report/);
    assert.equal(app.byId('new-name').value, '');
    assert.equal(app.byId('new-name').placeholder, 'my_report');
    app.byId('new-name').value = 'new_report';
    app.byId('new-name').dispatchEvent(new app.window.Event('input', { bubbles: true }));
    app.byId('name-form').dispatchEvent(new app.window.Event('submit', { bubbles: true, cancelable: true }));
    await waitFor(() => app.document.querySelectorAll('.node').length === 3);
    const request = app.calls.find(({ url }) => url === '/api/reports/create');
  assert.deepEqual(JSON.parse(request.options.body), { report_id: 'new_report', location: 'local', period_type: 'monthly' });
    assert.equal(app.calls.filter(({ url, options }) => options.method === 'PUT' || url === '/api/reports').length, 0);
    assert.equal(app.byId('draft-state').textContent, 'All changes saved');
    assert.ok(app.document.querySelector('[data-report="new_report"].active'));
    assert.match(app.byId('notice').textContent, /workbook.*template/i);
    assert.ok(app.document.querySelector('[data-field="columns"]'));
    assert.equal(app.document.querySelector('[data-field="stop_body"]').value, 'default');
    assert.deepEqual(app.report.sql, {});
    assert.equal(app.reports.get('local/monthly_sales').sql.summary, 'select * from inputs.sales');
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('node name hints follow the selected type without filling in a name', async () => {
  const app = await openApp();
  try {
    for (const [type, hint] of Object.entries({
      source: 'source_workbook',
      'source:outlook': 'source_email',
      'source:attachment': 'attachment',
      excel_table: 'raw_data',
      email_table: 'email_data',
      'source:api': 'source_api',
      json_table: 'json_data',
      dbt_table: 'transformed_data',
      excel_report: 'output_report',
    })) {
      await app.click('#add-step');
      await app.click(`[data-add="${type}"]`);
      assert.equal(app.byId('new-name').placeholder, hint, type);
      assert.equal(app.byId('new-name').value, '');
      await app.click('#name-dialog .dialog-actions button[type="button"]');
    }
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('canvas stages group actions and neutral cards show specific types and outputs', async () => {
  const app = await openApp();
  try {
    assert.equal(app.document.querySelector('[data-node="source:sales_pack"] .node-heading strong').textContent, 'sales_pack');
    assert.deepEqual([...app.document.querySelectorAll('.stage-heading')].map(el =>
      [el.dataset.stage, el.querySelector('.stage-count').textContent]), [['Sources','1'],['Extraction','3'],['Processing','1'],['Reports','1']]);
    assert.equal(app.document.querySelectorAll('.stage-divider').length, 3);
    assert.equal(app.document.querySelector('[data-node="source:sales_pack"] .node-category').textContent, 'Workbook');
    assert.equal(app.document.querySelector('[data-node="raw"] .node-category').textContent, 'Excel table');
    assert.equal(app.document.querySelector('[data-node="summary"] .node-category').textContent, 'SQL');
    assert.equal(app.document.querySelector('[data-node="report"] .node-category').textContent, 'Excel report');
    assert.equal(app.document.querySelector('[data-node="raw"] .node-subtitle span').textContent, 'inputs.sales');
    assert.equal(app.document.querySelector('[data-node="report"] .node-subtitle span').textContent, 'monthly_sales.xlsx');
    assert.equal(app.document.querySelector('.node :is(.blue, .teal, .purple, .orange), .legend'), null);
    assert.equal(app.document.querySelector('[data-node="source:sales_pack"] [data-tag="network"]'), null);

    await app.click('#add-step');
    assert.deepEqual([...app.document.querySelectorAll('.choice-group')].map(group => [
      group.getAttribute('aria-label'), ...[...group.querySelectorAll('[data-add]')].map(button => button.textContent),
    ]), [
      ['Sources', 'Workbook source', 'Outlook Mail', 'Outlook Attachment', 'API Source'],
      ['Extraction', 'Import workbook data', 'Import email table', 'JSON Table'],
      ['Processing', 'Transform with SQL'],
      ['Reports', 'Build Excel report'],
    ]);
    await app.click('[data-add="excel_table"]');
    assert.match(app.byId('name-dialog').querySelector('h2').textContent, /Import workbook data/);
    app.byId('new-name').value = 'incoming_rows';
    app.byId('new-name').dispatchEvent(new app.window.Event('input', { bubbles: true }));
    app.byId('name-form').dispatchEvent(new app.window.Event('submit', { bubbles: true, cancelable: true }));
    await waitFor(() => app.document.querySelector('[data-node="incoming_rows"]'));
    assert.equal(app.document.querySelector('[data-field="sheet"]').value, 'Sheet1');
    await app.click('[aria-label="Configure raw"]');
    assert.equal(app.document.querySelector('[data-field="sheet"]').value, 'Sales');
    assert.equal(app.document.querySelector('[data-node="incoming_rows"] .node-heading strong').textContent, 'incoming_rows');
    assert.equal(app.document.querySelector('[data-node="incoming_rows"] .node-category').textContent, 'Excel table');
    assert.equal(app.document.querySelector('[data-stage="Extraction"] .stage-count').textContent, '4');

    await app.click('[aria-label="Configure sales_pack"]');
    await editSetting(app, 'path', String.raw`\\server\share\source.xlsx`, 'input');
    assert.equal(app.document.querySelector('[data-node="source:sales_pack"] [data-tag="network"]').textContent, 'Network');
    const sourceButton = app.document.querySelector('[data-node="source:sales_pack"] .node-select');
    const description = sourceButton.getAttribute('aria-describedby').split(/\s+/)
      .map(id => app.document.getElementById(id).textContent).join(' ');
    assert.match(description, /Workbook.*Network/);
    assert.match(description, /Press Space to toggle selection/);
    assert.equal(app.document.querySelector('[data-node="source:sales_pack"] .node-heading strong').textContent, 'sales_pack');
    await editSetting(app, 'path', 'source.xlsx', 'input');
    assert.equal(app.document.querySelector('[data-node="source:sales_pack"] [data-tag="network"]'), null);
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('a new report starts with column headers and can switch to an Excel Table and back', async () => {
  const app = await openApp();
  try {
    await app.click('#create-report');
    app.byId('new-name').value = 'new_report';
    app.byId('new-name').dispatchEvent(new app.window.Event('input', { bubbles: true }));
    app.byId('name-form').dispatchEvent(new app.window.Event('submit', { bubbles: true, cancelable: true }));
    await waitFor(() => app.document.querySelector('[data-report="new_report"].active'));

    const mode = app.document.querySelector('[data-field="extraction_mode"]');
    assert.ok(mode, 'The starter must offer an extraction method choice');
    assert.equal(mode.value, 'columns');
    assert.deepEqual(JSON.parse(app.document.querySelector('[data-field="columns"]').value), ['Column1']);
    assert.ok(app.document.querySelector('[data-group="body"]'));

    mode.focus();
    assert.equal(app.document.activeElement, mode);
    assert.equal(app.document.querySelector('[data-field="table_name"]'), null);
    assert.ok(app.document.querySelector('[data-field="columns"]'));
    assert.ok(app.document.querySelector('[data-group="body"]'));
    await editSetting(app, 'columns', '["region", "sales"]');
    await editSetting(app, 'stop_body', 'stop_before');
    await editSetting(app, 'stop_before', 'END', 'input');
    await editSetting(app, 'marker_header', 'region');
    await app.click('#save');
    assert.deepEqual(app.report.configuration.steps.raw, {
      type: 'excel_table', source: 'workbook', sheet: 'Sheet1',
      columns: ['region', 'sales'], stop_before: 'END', marker_header: 'region', target_table: 'inputs.data',
    });

    await editSetting(app, 'extraction_mode', 'table_name');
    assert.equal(app.document.activeElement, mode);
    await editSetting(app, 'table_name', 'SalesTable', 'input');
    assert.equal(app.document.querySelector('[data-group="body"]'), null);
    await app.click('#save');
    assert.deepEqual(app.report.configuration.steps.raw, {
      type: 'excel_table', source: 'workbook', sheet: 'Sheet1', table_name: 'SalesTable', target_table: 'inputs.data',
    });
    await editSetting(app, 'extraction_mode', 'columns');
    assert.deepEqual(JSON.parse(app.document.querySelector('[data-field="columns"]').value), ['region', 'sales']);
    assert.equal(app.document.querySelector('[data-field="stop_before"]').value, 'END');
    assert.equal(app.document.querySelector('[data-field="marker_header"]').value, 'region');
    await app.click('#save');
    assert.deepEqual(app.report.configuration.steps.raw, {
      type: 'excel_table', source: 'workbook', sheet: 'Sheet1',
      columns: ['region', 'sales'], stop_before: 'END', marker_header: 'region', target_table: 'inputs.data',
    });
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

async function dragPatternRow(app, source, target, after = false) {
  const rows = [...app.document.querySelectorAll('[data-pattern-row]')];
  const dataTransfer = { setData() {} };
  const dispatch = (index, type) => {
    const event = new app.window.MouseEvent(type, { bubbles: true, cancelable: true, clientY: after ? 1 : -1 });
    Object.defineProperty(event, 'dataTransfer', { value: dataTransfer });
    return rows[index].dispatchEvent(event);
  };
  assert.equal(rows[source].draggable, true);
  dispatch(source, 'dragstart');
  assert.equal(dispatch(target, 'dragover'), false);
  dispatch(target, 'drop');
  dispatch(source, 'dragend');
  await tick();
}

test('Earlier single-value settings retain the output name and type', async () => {
  const app = await openApp(undefined, undefined, undefined, { legacyValue: true });
  try {
    assert.equal(app.document.querySelector('[data-field="output"]').value, 'value');
    assert.equal(app.document.querySelector('[data-field="value_type"]').value, 'DOUBLE');
    await editSetting(app, 'anchor', 'Closing balance', 'input');
    await app.click('#save');
    const raw = app.report.configuration.steps.raw;
    assert.equal(raw.single_value, undefined);
    assert.deepEqual(raw.individual_values, [{ anchor: 'Closing balance', occurrence: 2, output: 'value', data_type: 'DOUBLE' }]);
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('Individual values isolate drafts and expose one template field per lookup', async () => {
  const app = await openApp();
  const field = key => app.document.querySelector(`[data-field="${key}"]`);
  const raw = () => app.report.configuration.steps.raw;
  try {
    await editSetting(app, 'occurrence', '2', 'input');
    await editSetting(app, 'column_types', '{"region":"VARCHAR"}');
    const mode = app.document.querySelector('[data-extract-kind="individual_values"]');
    assert.ok(mode);
    assert.equal(field('extraction_mode').options.length, 3);
    mode.focus();
    await app.click('[data-extract-kind="individual_values"]');
    assert.equal(app.document.querySelector('[data-node="raw"] .node-category').textContent, 'Excel values');
    assert.equal(app.document.activeElement, mode);
    assert.equal(field('extraction_mode'), null);
    assert.equal(app.document.querySelector('[data-value-options]').open, false);
    await app.click('[data-value-options] summary');
    assert.equal(field('anchor').placeholder, 'Total');
    assert.equal(app.document.querySelector('[data-group="body"]'), null);
    assert.equal(field('match_mode').value, 'unique');
    assert.equal(field('row_offset').value, '0');
    assert.equal(field('column_offset').value, '1');
    await editSetting(app, 'anchor', 'Total', 'input');
    await editSetting(app, 'row_offset', '-1', 'input');
    await editSetting(app, 'within', 'A1:D8', 'input');
    await editSetting(app, 'match_mode', 'number');
    await editSetting(app, 'occurrence', '3', 'input');
    await editSetting(app, 'value_type', 'DECIMAL(18,2)', 'input');
    await editSetting(app, 'output', 'balance', 'input');
    await app.click('[data-extract-kind="table"]');
    assert.equal(field('extraction_mode').value, 'columns');
    await editSetting(app, 'extraction_mode', 'table_name');
    await editSetting(app, 'extraction_mode', 'columns');
    assert.equal(field('occurrence').value, '2');
    assert.deepEqual(JSON.parse(field('column_types').value), { region: 'VARCHAR' });
    await app.click('[data-extract-kind="individual_values"]');
    await app.click('[data-value-add]');
    const second = app.document.querySelector('[data-value-row="1"] [data-field="anchor"]');
    assert.ok(second);
    second.value = 'Balance';
    second.dispatchEvent(new app.window.Event('input', { bubbles: true }));
    await tick();
    await app.click('#save');
    assert.equal(raw().individual_values, undefined);
    assert.match(app.document.querySelector('[data-value-error]').textContent, /alias/i);
    second.value = 'Total Assets';
    second.dispatchEvent(new app.window.Event('input', { bubbles: true }));
    await tick();
    await app.click('[data-value-add]');
    await app.click('[data-value-row="2"] [data-value-remove]');
    await app.click('#save');
    assert.deepEqual(raw().individual_values, [{ anchor:'Total', row_offset:-1,
      within:'A1:D8', occurrence:3, output:'balance', data_type:'DECIMAL(18,2)' }, {anchor:'Total Assets'}]);
    assert.equal(raw().column_types, undefined);
    assert.equal(raw().columns, undefined);
    assert.equal(raw().occurrence, undefined);
    await app.click('[data-report="monthly_sales"]');
    assert.equal(field('match_mode').value, 'number');
    assert.equal(field('occurrence').value, '3');
    await editSetting(app, 'occurrence', '0', 'input');
    await app.click('#save');
    assert.equal(raw().individual_values[0].occurrence, 3);
    await editSetting(app, 'match_mode', 'last');
    await app.click('#save');
    assert.equal(raw().individual_values[0].occurrence, 'last');
    await app.click('[aria-label="Configure report"]');
    await app.click('[data-dependency="raw"]');
    const tables = app.document.querySelector('[aria-label="Available tables"]');
    assert.match(tables.textContent, /data.raw.balance/);
    assert.ok(tables.textContent.includes('data.raw["Total Assets"]'));
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('Excel table selection persists, switches modes and clears both optional fields', async () => {
  const app = await openApp();
  const group = () => app.document.querySelector('[data-group="table-selection"]');
  const field = key => group().querySelector(`[data-field="${key}"]`);
  const raw = () => app.report.configuration.steps.raw;
  try {
    assert.equal(group().open, false);
    assert.equal(group().nextElementSibling.dataset.group, 'body');
    await app.click('[data-group="table-selection"] summary');
    assert.equal(field('occurrence').value, '');
    assert.equal(field('within').value, '');
    await editSetting(app, 'within', 'E3:G500', 'input');
    await editSetting(app, 'occurrence', '2', 'input');
    await app.click('#save');
    assert.equal(raw().within, 'E3:G500');
    assert.equal(raw().occurrence, 2);
    await app.click('[data-report="monthly_sales"]');
    assert.match(group().querySelector('summary').textContent, /E3:G500.*2/);
    await editSetting(app, 'extraction_mode', 'column_pattern');
    assert.equal(field('within').value, 'E3:G500');
    assert.equal(field('occurrence').value, '2');
    await editSetting(app, 'extraction_mode', 'table_name');
    assert.equal(group(), null);
    await editSetting(app, 'table_name', 'Sales', 'input');
    await app.click('#save');
    assert.equal(raw().within, undefined);
    assert.equal(raw().occurrence, undefined);
    await editSetting(app, 'extraction_mode', 'columns');
    assert.equal(field('within').value, 'E3:G500');
    assert.equal(field('occurrence').value, '2');
    await editSetting(app, 'within', '', 'input');
    await editSetting(app, 'occurrence', '', 'input');
    await app.click('#save');
    assert.equal(raw().within, undefined);
    assert.equal(raw().occurrence, undefined);
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('Excel table selection rejects invalid drafts and isolates them from named tables', async () => {
  const app = await openApp();
  try {
    for (const [key, values] of [
      ['within', ['A:B', 'B1:A2', 'A2:A1', 'A1:XFE4', 'A1:B1048577', 'A0:A5']],
      ['occurrence', ['0', '-1', '2.5', 'two']],
    ]) {
      for (const value of values) {
        await editSetting(app, key, value, 'input');
        assert.equal(app.document.querySelector(`[data-field="${key}"]`).getAttribute('aria-invalid'), 'true');
      }
    }
    await editSetting(app, 'extraction_mode', 'table_name');
    await editSetting(app, 'table_name', 'Sales', 'input');
    await app.click('#save');
    assert.equal(app.report.configuration.steps.raw.table_name, 'Sales');
    await editSetting(app, 'extraction_mode', 'columns');
    assert.equal(app.document.querySelector('[data-field="within"]').value, 'A0:A5');
    assert.equal(app.document.querySelector('[data-field="occurrence"]').value, 'two');
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('consecutive columns is opt-in, persists and only applies to column headers', async () => {
  const app = await openApp();
  const selector = '[data-field="require_consecutive_columns"]';
  const checkbox = () => app.document.querySelector(selector);
  try {
    assert.equal(checkbox().checked, false);
    await app.click(selector);
    await app.click('#save');
    assert.equal(app.report.configuration.steps.raw.require_consecutive_columns, true);
    await app.click('[data-report="monthly_sales"]');
    assert.equal(checkbox().checked, true);
    for (const mode of ['table_name', 'column_pattern']) {
      await editSetting(app, 'extraction_mode', mode);
      assert.equal(checkbox(), null);
    }
    await editSetting(app, 'extraction_mode', 'columns');
    assert.equal(checkbox().checked, true);
    await app.click(selector);
    await app.click('#save');
    assert.equal(app.report.configuration.steps.raw.require_consecutive_columns, false);
    await app.click(selector);
    await editSetting(app, 'extraction_mode', 'column_pattern');
    await app.click('#save');
    assert.equal(app.report.configuration.steps.raw.require_consecutive_columns, undefined);
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('exact column layout edits, drags, saves and reloads an ordered pattern', async () => {
  const app = await openApp();
  const rows = () => [...app.document.querySelectorAll('[data-pattern-row]')];
  const editRow = async (index, field, value, event) => {
    const control = rows()[index].querySelector(`[data-pattern-${field}]`);
    control.value = value;
    control.dispatchEvent(new app.window.Event(event, { bubbles: true }));
    await tick();
  };
  try {
    assert.equal(rows().length, 0);
    await editSetting(app, 'extraction_mode', 'column_pattern');
    assert.equal(app.document.querySelector('[data-field="columns"]'), null);
    assert.equal(rows().length, 2);
    await editRow(0, 'name', 'definedcol1', 'input');
    await editRow(1, 'name', 'definedcol2', 'input');
    await app.click('[data-pattern-add]');
    await app.click('#save');
    assert.match(app.byId('notice').textContent, /enter a name/i);
    assert.equal(app.calls.filter(({ options }) => options.method === 'PUT').length, 0);
    await editRow(2, 'type', 'capture', 'change');
    await editRow(2, 'name', 'someId', 'input');
    await dragPatternRow(app, 2, 0);
    for (const index of [3, 4]) {
      await app.click('[data-pattern-add]');
      await editRow(index, 'type', 'skip_blank', 'change');
      assert.equal(rows()[index].querySelector('[data-pattern-name]'), null);
      await dragPatternRow(app, index, index - 2);
    }
    await dragPatternRow(app, 0, 4, true);
    assert.equal(rows()[4].querySelector('[data-pattern-name]').value, 'someId');
    await dragPatternRow(app, 4, 0);
    const pattern = [
      { type: 'capture', name: 'someId' }, { type: 'skip_blank' }, { type: 'skip_blank' },
      { type: 'header', name: 'definedcol1' }, { type: 'header', name: 'definedcol2' },
    ];
    await editSetting(app, 'stop_body', 'stop_before');
    await editSetting(app, 'stop_before', 'END', 'input');
    const marker = () => app.document.querySelector('[data-field="marker_header"]');
    assert.deepEqual([...marker().options].map((option) => option.value), ['', 'someId', 'definedcol1', 'definedcol2']);
    await editSetting(app, 'marker_header', 'someId');
    await app.click('#save');
    assert.deepEqual(app.report.configuration.steps.raw.column_pattern, pattern);
    assert.equal(app.report.configuration.steps.raw.columns, undefined);

    await app.click('[data-report="monthly_sales"]');
    assert.equal(app.document.querySelector('[data-field="extraction_mode"]').value, 'column_pattern');
    assert.deepEqual(rows().map((row) => row.querySelector('[data-pattern-name]')?.value), ['someId', undefined, undefined, 'definedcol1', 'definedcol2']);
    assert.equal(marker().value, 'someId');
    await editSetting(app, 'extraction_mode', 'table_name');
    assert.equal(rows().length, 0);
    assert.equal(app.document.querySelector('[data-group="body"]'), null);
    await editSetting(app, 'extraction_mode', 'column_pattern');
    assert.equal(rows().length, 5);
    assert.equal(marker().value, 'someId');
    await editSetting(app, 'extraction_mode', 'columns');
    assert.equal(rows().length, 0);
    assert.ok(app.document.querySelector('[data-field="columns"]'));
    assert.equal(marker().value, '');
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('extraction mode changes and keyboard pattern moves preserve authored marker references', async () => {
  const app = await openApp();
  try {
    const saved = app.report.configuration.steps.raw;
    Object.assign(saved, { columns: ['Straße', 'amount'], stop_before: 'END', marker_header: 'STRASSE' });
    await app.click('[data-report="monthly_sales"]');
    await editSetting(app, 'extraction_mode', 'table_name');
    await editSetting(app, 'extraction_mode', 'columns');
    const marker = () => app.document.querySelector('[data-field="marker_header"]');
    assert.equal(marker().value, 'STRASSE');
    await editSetting(app, 'extraction_mode', 'column_pattern');
    const second = app.document.querySelector('[data-pattern-row="1"]');
    second.focus();
    second.dispatchEvent(new app.window.KeyboardEvent('keydown', { altKey: true, key: 'ArrowUp', bubbles: true }));
    await tick();
    assert.equal(app.document.activeElement.getAttribute('data-pattern-row'), '0');
    assert.equal(marker().value, 'STRASSE');
    await app.click('#save');
    assert.equal(app.report.configuration.steps.raw.marker_header, 'STRASSE');
    assert.deepEqual(app.report.configuration.steps.raw.column_pattern.map((entry) => entry.name), ['amount', 'Straße']);
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('switching from invalid column JSON to a native table clears the inactive draft', async () => {
  const app = await openApp();
  try {
    await editSetting(app, 'columns', 'invalid json');
    assert.equal(app.document.querySelector('[data-field="columns"]').getAttribute('aria-invalid'), 'true');
    await editSetting(app, 'extraction_mode', 'table_name');
    await editSetting(app, 'table_name', 'SalesTransactions', 'input');
    await app.click('#save');
    assert.equal(app.report.configuration.steps.raw.table_name, 'SalesTransactions');
    assert.equal(app.report.configuration.steps.raw.columns, undefined);
    assert.equal(app.calls.filter(({ options }) => options.method === 'PUT').length, 1);
    await editSetting(app, 'extraction_mode', 'columns');
    const restored = app.document.querySelector('[data-field="columns"]');
    assert.equal(restored.value, 'invalid json');
    assert.equal(restored.getAttribute('aria-invalid'), 'true');
    await app.click('#save');
    assert.equal(app.calls.filter(({ options }) => options.method === 'PUT').length, 1);
    assert.match(app.byId('notice').textContent, /highlighted settings/);
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('Create report uses the shared default and checks names in the chosen destination', async () => {
  const app = await openApp(undefined, undefined, undefined, { shared: true });
  try {
    await app.click('#create-report');
    const destination = app.document.querySelector('#name-dialog select');
    assert.equal(destination.value, 'shared');
    const name = app.byId('new-name');
    name.value = 'MONTHLY_SALES';
    name.dispatchEvent(new app.window.Event('input', { bubbles: true }));
    app.byId('name-form').dispatchEvent(new app.window.Event('submit', { bubbles: true, cancelable: true }));
    await tick();
    assert.equal(name.checkValidity(), false);
    assert.ok(!app.calls.some(({ url }) => url === '/api/reports/create'));
    name.value = 'team_report';
    name.dispatchEvent(new app.window.Event('input', { bubbles: true }));
    app.byId('name-form').dispatchEvent(new app.window.Event('submit', { bubbles: true, cancelable: true }));
    await waitFor(() => app.document.querySelector('[data-report="team_report"]'));
    assert.deepEqual(JSON.parse(app.calls.find(({ url }) => url === '/api/reports/create').options.body), { report_id: 'team_report', location: 'shared', period_type: 'monthly' });
    assert.match(app.byId('report-location').textContent, /Shared/);
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('canceling Create report preserves an unsaved draft and creates nothing', async () => {
  const app = await openApp();
  try {
    await app.click('[aria-label="Configure summary"]');
    const sql = app.byId('model-sql');
    sql.value = 'select 123 as keep_me';
    sql.dispatchEvent(new app.window.Event('input', { bubbles: true }));
    app.window.confirm = () => false;
    await app.click('#create-report');
    if (app.byId('name-form')) {
      app.byId('new-name').value = 'new_report';
      app.byId('new-name').dispatchEvent(new app.window.Event('input', { bubbles: true }));
      app.byId('name-form').dispatchEvent(new app.window.Event('submit', { bubbles: true, cancelable: true }));
      await tick();
    }
    assert.ok(!app.calls.some(({ url }) => url === '/api/reports/create'));
    assert.equal(app.byId('model-sql').value, 'select 123 as keep_me');
    assert.equal(app.byId('draft-state').textContent, 'Unsaved changes');
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

for (const condition of ['failInitialReport', 'emptyReports']) {
  test(`Create report is available when ${condition}`, async () => {
    const app = await openApp(undefined, undefined, undefined, { [condition]: true });
    try {
      assert.equal(app.byId('report-title').textContent, 'No report selected');
      assert.match(app.document.title, /^No report selected/);
      assert.equal(app.byId('report-location'), null);
      assert.equal(app.byId('create-report').disabled, false);
      await app.click('#create-report');
      app.byId('new-name').value = 'fresh_report';
      app.byId('new-name').dispatchEvent(new app.window.Event('input', { bubbles: true }));
      app.byId('name-form').dispatchEvent(new app.window.Event('submit', { bubbles: true, cancelable: true }));
      await waitFor(() => app.document.querySelectorAll('.node').length === 3);
      assert.equal(app.report.configuration.report_id, 'fresh_report');
      assert.equal(app.byId('report-title').textContent, 'Fresh report');
      assert.match(app.document.title, /^Fresh report/);
      assert.deepEqual(app.errors, []);
    } finally { app.close(); }
  });
}

function runNode(app, id) {
  return app.document.querySelector(`[data-node="${id}"]`);
}

async function toggleRunNode(app, id, modifier = 'ctrlKey', target = '.node-select') {
  const element = runNode(app, id).querySelector(target);
  for (const type of ['pointerdown', 'pointerup', 'click']) {
    element.dispatchEvent(new app.window.MouseEvent(type, { bubbles: true, [modifier]: true }));
  }
  await tick();
}

test('SQL references appear as check inputs without a transform edge', async () => {
  const app = await openApp(undefined, undefined, undefined, {
    checks: { raw: { tie: { sql: 'select * from inputs.targets' } } },
    inferredCheckInputs: { 'raw:tie': ['targets'] },
  });
  try {
    await app.click('[data-node="raw"] .check-card');
    await waitFor(() => app.byId('asset-checks')?.open);
    assert.match(app.byId('asset-checks').textContent, /Detected dependencies.*inputs.targets/);
    assert.equal(app.document.querySelector('#asset-checks input[type="checkbox"]'), null);
    assert.equal(app.document.querySelectorAll('.edges path[stroke-dasharray]').length, 1);
    assert.equal(app.byId('run-selected').disabled, true);
    await editInput(app, '#asset-checks textarea', 'select * from inputs.missing');
    await waitFor(() => app.byId('asset-checks').textContent.includes('Unknown report table inputs.missing'));
    assert.equal(app.document.querySelectorAll('.edges path[stroke-dasharray]').length, 0);
    await editInput(app, '#asset-checks textarea', 'select * from inputs.sales');
    await waitFor(() => app.byId('asset-checks').textContent.includes('Target only'));
    assert.ok(!app.calls.some(c => c.options.method === 'PUT'));
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('SQL checks keep their own run action, comparison input and dotted card', async () => {
  const app = await openApp();
  try {
    await app.click('[aria-label="Configure raw"]');
    assert.equal(app.document.querySelector('.inspector-content > wb-sql-checks:last-child #asset-checks')?.open, false);
    await app.click('#asset-checks summary');
    await editInput(app, '#asset-checks input', 'sales_tie');
    await editInput(app, '#asset-checks select', 'value', 'change');
    await editInput(app, '#asset-checks .field:last-of-type select', 'targets', 'change');
    await app.click('#asset-checks button');
    const sql = app.document.querySelector('#asset-checks textarea').value;
    assert.match(sql, /count\(\*\) FROM inputs.sales/);
    assert.match(sql, /count\(\*\) FROM inputs.targets/);
    await waitFor(() => app.document.querySelector('#asset-checks .inputs')?.textContent.includes('inputs.targets'));
    await app.click('[aria-label="Configure summary"]');
    await app.click('[data-node="raw"] .check-card');
    await waitFor(() => app.byId('asset-checks')?.open);
    assert.equal(app.document.activeElement, app.document.querySelector('#asset-checks summary'));
    assert.equal(app.document.querySelectorAll('.edges path[stroke-dasharray]').length, 1);
    assert.equal(app.byId('run-selected').disabled, true);
    await app.click('#asset-checks .actions .primary');
    await waitFor(() => app.calls.some(c => c.url === '/api/runs' && c.options.method === 'POST'));
    const launch = app.calls.find(c => c.url === '/api/runs' && c.options.method === 'POST');
    assert.equal(JSON.parse(launch.options.body).check_name, 'sales_tie');
    const saved = app.calls.find(c => c.options.method === 'PUT' && c.url.startsWith('/api/report?'));
    assert.equal('compare_with' in JSON.parse(saved.options.body).configuration.checks.raw.sales_tie, false);
    assert.equal(JSON.parse(launch.options.body).asset_id, 'raw');
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('Run selected uses the node itself, including keyboard and Cmd+click', async () => {
  const app = await openApp();
  try {
    assert.equal(app.document.querySelector('.node input[type="checkbox"]'), null);
    const toolbar = app.document.querySelector('.canvas-toolbar');
    const hint = () => app.document.querySelector('.canvas-panel footer');
    assert.equal(toolbar.querySelector('.zoom-controls'), null);
    assert.doesNotMatch(toolbar.textContent, /Workflow canvas|Ctrl.*click/i);
    assert.equal(hint(), null);
    await app.click('[aria-label="Configure summary"]');
    assert.match(hint().textContent, /Ctrl.*click to select nodes/i);
    assert.doesNotMatch(hint().textContent, /drag empty space/i);
    const raw = runNode(app, 'raw');
    const button = raw.querySelector('.node-select');
    await toggleRunNode(app, 'raw', 'metaKey', '.node-subtitle');
    assert.ok(raw.classList.contains('marked'));
    assert.ok(hint());
    await toggleRunNode(app, 'products');
    assert.equal(hint(), null);
    await toggleRunNode(app, 'products');
    assert.ok(hint());
    await toggleRunNode(app, 'raw');
    assert.equal(raw.classList.contains('marked'), false);
    assert.equal(hint(), null);
    button.focus();
    for (const repeat of [false, true]) {
      const key = new app.window.KeyboardEvent('keydown', { key: ' ', code: 'Space', repeat, cancelable: true, bubbles: true });
      button.dispatchEvent(key);
      assert.equal(key.defaultPrevented, true);
    }
    await tick();
    assert.ok(raw.classList.contains('marked'));
    assert.ok(app.byId('model-sql'));
    assert.match(app.byId('run-selected').textContent, /Run selected \(1\)/);
    await app.click('[aria-label="Configure raw"]');
    assert.ok(raw.classList.contains('marked'));
    assert.equal(app.byId('model-sql'), null);
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('Run selected keeps settings focus, saves once and submits one exact selection', async () => {
  const app = await openApp();
  try {
    await app.click('[aria-label="Configure summary"]');
    await editInput(app, '#model-sql', 'select 42 as total');
    assert.equal(app.byId('run-selected').disabled, true);
    await toggleRunNode(app, 'raw');
    assert.ok(app.byId('model-sql'));
    assert.equal(runNode(app, 'raw').classList.contains('marked'), true);
    await toggleRunNode(app, 'source:sales_pack');
    await toggleRunNode(app, 'summary');
    assert.match(app.byId('run-selected').textContent, /Run selected \(3\)/);
    await app.click('#run-selected');
    await waitFor(() => app.byId('run-detail'));
    const calls = app.calls.filter(c => c.options.method === 'POST');
    assert.deepEqual(calls.map(c => c.url), ['/api/runs/selection']);
    const body = JSON.parse(calls[0].options.body);
    assert.deepEqual(body.asset_ids, ['raw', 'source:sales_pack', 'summary']);
    assert.equal(body.revision, 'local-saved');
    assert.equal(body.mode, 'selected');
    assert.match(app.byId('run-detail').textContent, /source:sales_pack/);
    assert.equal(runNode(app, 'raw').classList.contains('marked'), false);
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('Run selected offers missing nodes without resubmitting and supports Clear', async () => {
  const app = await openApp(undefined, undefined, undefined, { upstreamError: true });
  try {
    await toggleRunNode(app, 'summary');
    await app.click('#run-selected');
    await app.click('#add-missing-assets');
    assert.equal(runNode(app, 'raw').classList.contains('marked'), true);
    assert.equal(runNode(app, 'summary').classList.contains('marked'), true);
    assert.equal(app.calls.filter(c => c.url === '/api/runs/selection').length, 1);
    await app.click('#clear-selection');
    assert.equal(app.byId('run-selected').disabled, true);
    assert.equal(app.document.querySelector('.canvas-panel footer'), null);
  } finally { app.close(); }
});

test('shared-only selection under All variants omits account and batch refresh', async () => {
  const app = await openApp(undefined, undefined, undefined, { variants: ['A', 'B'] });
  try {
    await app.click('[data-node="raw"] .node-select');
    app.window.confirm = () => true;
    await app.click('#inspector [data-field="scope"]');
    await app.click('#save');
    await waitFor(() => app.report.configuration.steps.raw.scope === 'shared');
    await app.click('#refresh-shared');
    await toggleRunNode(app, 'raw');
    assert.equal(app.byId('run-selected').disabled, false);
    await app.click('#run-selected');
    const posts = app.calls.filter(c => c.options.method === 'POST');
    assert.deepEqual(posts.map(c => c.url), ['/api/runs/selection']);
    const payload = JSON.parse(posts[0].options.body);
    assert.deepEqual(payload.asset_ids, ['raw']);
    assert.equal(payload.variant, undefined);
    assert.equal(payload.refresh_shared, undefined);
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('Run selected requires a specific variant and never falls back to a batch', async () => {
  const app = await openApp(undefined, undefined, undefined, { variants: ['A', 'B'] });
  try {
    await toggleRunNode(app, 'raw');
    assert.equal(app.byId('run-selected').disabled, true);
    await editInput(app, '#run-variant', 'B', 'change');
    assert.equal(runNode(app, 'raw').classList.contains('marked'), false);
    await toggleRunNode(app, 'raw');
    await app.click('#run-selected');
    const posts = app.calls.filter(c => c.options.method === 'POST');
    assert.deepEqual(posts.map(c => c.url), ['/api/runs/selection']);
    assert.equal(JSON.parse(posts[0].options.body).variant, 'B');
  } finally { app.close(); }
});

test('Run selected retains choices on a shared save conflict', async () => {
  const app = await openApp(undefined, undefined, undefined, { shared: true, conflictOnSave: true });
  try {
    await app.click('[aria-label="Configure summary"]');
    await editInput(app, '#model-sql', 'select 42 as total');
    await toggleRunNode(app, 'summary');
    await app.click('#run-selected');
    assert.equal(app.calls.some(c => c.options.method === 'POST'), false);
    assert.equal(runNode(app, 'summary').classList.contains('marked'), true);
  } finally { app.close(); }
});

test('running one asset saves its SQL draft and submits only that asset', async () => {
  const app = await openApp();
  try {
    await app.click('[aria-label="Configure summary"]');
    const sql = app.byId('model-sql');
    sql.value = 'select 42 as total';
    sql.dispatchEvent(new app.window.Event('input', { bubbles: true }));
    await tick();
    assert.ok(app.byId('run-asset'), 'Selected nodes need a Run this asset action');
    await app.click('#run-asset');
    await waitFor(() => app.calls.some(({ url, options }) => url === '/api/runs' && options.method === 'POST'));
    const runIndex = app.calls.findIndex(({ url, options }) => url === '/api/runs' && options.method === 'POST');
    const saveIndex = app.calls.findIndex(({ url, options }) => url.startsWith('/api/report?') && options.method === 'PUT');
    assert.ok(saveIndex >= 0 && saveIndex < runIndex);
    const request = JSON.parse(app.calls[runIndex].options.body);
    assert.equal(request.asset_id, 'summary');
    assert.equal(request.month, '2026-10');
    assert.equal(request.revision, 'local-saved');
    assert.match(app.document.body.textContent, /summary/);
  } finally { app.close(); }
});

test('new workbook nodes keep the original filename and existing nodes can choose it', async () => {
  const app = await openApp();
  try {
    await app.click('[aria-label="Configure sales_pack"]');
    assert.equal(app.document.querySelector('[data-field="filename_mode"]').value, 'custom');
    assert.equal(app.document.querySelector('[data-field="output_filename"]').value, 'sales_pack.xlsx');
    const mode = app.document.querySelector('[data-field="filename_mode"]');
    mode.value = 'original';
    mode.dispatchEvent(new app.window.Event('change', { bubbles: true }));
    await app.click('#save');
    await waitFor(() => app.report.configuration.sources.sales_pack.filename_mode === 'original');
    assert.equal(app.document.querySelector('[data-field="output_filename"]'), null);

    await app.click('#add-step');
    await app.click('[data-add="source"]');
    const name = app.byId('new-name');
    name.value = 'network_pack';
    name.dispatchEvent(new app.window.Event('input', { bubbles: true }));
    app.byId('name-form').dispatchEvent(new app.window.Event('submit', { bubbles: true, cancelable: true }));
    await waitFor(() => app.document.querySelector('[data-node="source:network_pack"]'));
    assert.equal(app.document.querySelector('[data-field="filename_mode"]').value, 'original');
    await app.click('#save');
    await waitFor(() => app.report.configuration.sources.network_pack?.filename_mode === 'original');
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('API source and independent JSON tables save separately and preview without fetching', async () => {
  const app = await openApp();
  const add = async (type, name) => {
    await app.click('#add-step');
    await app.click(`[data-add="${type}"]`);
    await editInput(app, '#new-name', name);
    app.byId('name-form').dispatchEvent(new app.window.Event('submit', { bubbles: true, cancelable: true }));
    await waitFor(() => app.document.querySelector(`[data-node="${type.startsWith('source:') ? 'source:' : ''}${name}"]`));
  };
  try {
    await add('source:api', 'feed');
    const inspector = app.byId('inspector');
    assert.doesNotMatch(inspector.textContent, /authenticator|credentials|authentication/i);
    assert.equal(app.document.querySelector('[data-node="source:feed"] .port-in'), null);
    assert.equal(inspector.querySelector('[data-field="filename_mode"]'), null);
    assert.equal(inspector.querySelector('[data-field="target_table"]'), null);
    assert.ok(inspector.textContent.includes('{"limit":"100"}'));
    await editSetting(app, 'url', 'https://sales.example.com/orders', 'input');
    await editSetting(app, 'params', '{"region":2}');
    await app.click('#save');
    assert.equal(app.report.configuration.sources.feed, undefined);
    await editSetting(app, 'params', '{"region":"North"}');
    await app.click('#save');
    await waitFor(() => app.report.configuration.sources.feed);
    assert.equal(app.report.configuration.sources.feed.api.params.region, 'North');
    await add('json_table', 'orders');
    assert.ok(app.document.querySelector('[data-node="orders"] .port-in'));
    assert.equal(inspector.querySelector('[data-field="url"]'), null);
    assert.ok(inspector.textContent.includes('data.records'));
    await editSetting(app, 'records_path', 'data.orders', 'input');
    await editSetting(app, 'fields', '{"id":"VARCHAR","items":"JSON"}');
    await add('json_table', 'detail');
    await editSetting(app, 'records_path', 'data.orders', 'input');
    await editSetting(app, 'fields', '{"id":"VARCHAR","sku":{"path":["items","sku"]}}');
    await editSetting(app, 'expand', '["items"]');
    await app.click('[data-field="keep_empty"]');
    await app.click('#save');
    await waitFor(() => app.report.configuration.steps.detail);
    const {orders, detail} = app.report.configuration.steps;
    assert.equal(orders.depends_on[0], 'source:feed');
    assert.equal(detail.depends_on[0], 'source:feed');
    assert.equal(orders.fields.items, 'JSON');
    assert.equal(orders.expand, undefined);
    assert.equal(detail.expand[0], 'items');
    assert.equal(detail.keep_empty, false);
    const fetch = app.window.fetch;
    app.window.fetch = async (url, options) => {
      if (url !== '/api/json-preview') return fetch(url, options);
      assert.equal(JSON.parse(options.body).settings.fields.sku.path[1], 'sku');
      return {ok:true,json:async()=>({revision:'abc123',input_rows:2,output_rows:3,cells:6,repeated_bytes:4,columns:['id','sku']})};
    };
    await app.click('[data-json-preview]');
    await waitFor(() => inspector.textContent.includes('abc123'));
    assert.match(inspector.textContent, /1.5.*×/);
    await app.click('[aria-label="Configure orders"]');
    assert.equal(inspector.querySelector('[data-field="records_path"]').value, 'data.orders');
    assert.ok(!inspector.textContent.includes('abc123'));
    await app.click('[aria-label="Configure feed"]');
    await editSetting(app, 'url', 'https://other.example.com/orders', 'input');
    assert.equal(inspector.querySelector('[data-trust-origin]'), null);
    await app.click('#save');
    await waitFor(() => app.report.configuration.sources.feed.api.url === 'https://other.example.com/orders');
    assert.equal(app.calls.some(call => call.url === '/api/trusted-origins'), false);
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('email picker requires headers and saves an independent typed column mapping', async () => {
  const app = await openApp(undefined, undefined, undefined, {
    mailSources: { close_mail: { outlook: { folder: 'Inbox', subject: ['Sales'] } } },
  });
  try {
    await app.click('#add-step');
    await app.click('[data-add="email_table"]');
    app.byId('new-name').value = 'by_region';
    app.byId('new-name').dispatchEvent(new app.window.Event('input', { bubbles: true }));
    app.byId('name-form').dispatchEvent(new app.window.Event('submit', { bubbles: true, cancelable: true }));
    await waitFor(() => app.document.querySelector('[data-node="by_region"]'));
    assert.equal(app.document.querySelector('[data-field="required_headers"]').placeholder, 'Column1\nColumn2');
    await app.click('#save');
    assert.equal(app.report.configuration.steps.by_region, undefined);
    await app.click('[data-preview-tables]');
    await waitFor(() => app.document.querySelector('[data-select-table]'));
    assert.match(app.byId('inspector').textContent, /<img src=x>/);
    assert.equal(app.byId('inspector').querySelector('img'), null);
    await app.click('[data-select-table]');
    await app.click('[aria-label="Remove column 1"]');
    await editSetting(app, 'output-0', 'amount', 'input');
    await editSetting(app, 'type-0', 'INTEGER', 'input');
    await app.click('#save');
    await waitFor(() => app.report.configuration.steps.by_region);
    const step = app.report.configuration.steps.by_region;
    assert.deepEqual([...step.required_headers], ['Region', 'Sales']);
    assert.deepEqual([...step.depends_on], ['source:close_mail']);
    assert.equal(step.occurrence, 2);
    assert.equal(step.target_table, 'inputs.by_region');
    assert.deepEqual(JSON.parse(JSON.stringify(step.mappings)), [{ source: 'Sales', output: 'amount', data_type: 'INTEGER' }]);
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('Outlook Mail connects to independent workbook and PDF Outlook Attachment nodes', async () => {
  const app = await openApp();
  try {
    const add = async (type, name) => {
      await app.click('#add-step');
      await app.click(`[data-add="${type}"]`);
      app.byId('new-name').value = name;
      app.byId('new-name').dispatchEvent(new app.window.Event('input', { bubbles: true }));
      app.byId('name-form').dispatchEvent(new app.window.Event('submit', { bubbles: true, cancelable: true }));
      await waitFor(() => app.document.querySelector(`[data-node="source:${name}"]`));
    };
    await add('source:outlook', 'close_mail');
    await app.click('#rename-node');
    assert.equal(app.byId('new-name').placeholder, 'source_email');
    assert.equal(app.byId('new-name').value, 'close_mail');
    await app.click('#name-dialog .dialog-actions button[type="button"]');
    assert.equal(app.document.querySelector('[data-field=mailbox]'), null);
    await editSetting(app, 'subject', 'Sales and inventory', 'input');
    const search = app.byId('inspector').querySelector('[data-field="sender"]').closest('details');
    assert.equal(search.open, false);
    assert.equal(app.document.querySelector('[data-field=exact_match]').checked, true);
    await app.click('[data-field=exact_match]');
    await app.click('[data-add-subject]');
    await editSetting(app, 'subject-1', 'Revised', 'input');
    await app.click('[data-add-subject]');
    await app.click('[aria-label="Remove subject 3"]');
    await editSetting(app, 'date_from', '{{ reporting_period.calendar_start:YYYY-MM-DD }}', 'input');
    await editSetting(app, 'date_to', '2026-10-31', 'input');
    await add('source:attachment', 'sales');
    await editSetting(app, 'mail', 'close_mail');
    const saved = app.document.querySelector('[data-field="output_filename"]');
    assert.equal(saved.required, false);
    assert.equal(saved.value, '');
    assert.equal(saved.placeholder, 'Leave blank to use original attachment filename');
    await editSetting(app, 'filename', '{{ run.variant }} - Sales.xlsx', 'input');
    await editSetting(app, 'output_filename', 'Report.xlsx', 'input');
    await editSetting(app, 'output_filename', '', 'input');
    await editSetting(app, 'fallback_path', '\\\\server\\share\\sales.xlsx', 'input');
    await add('source:attachment', 'briefing');
    await editSetting(app, 'mail', 'close_mail');
    await editSetting(app, 'filename', 'briefing.pdf', 'input');
    await editSetting(app, 'output_filename', '{{ run.variant }} - briefing.pdf', 'input');
    await app.click('#save');
    await waitFor(() => app.report.configuration.sources.briefing?.attachment);
    const outlook = app.report.configuration.sources.close_mail.outlook;
    assert.deepEqual([...outlook.subject], ['Sales and inventory', 'Revised']);
    assert.equal(outlook.exact_match, false);
    assert.equal(outlook.date_from, '{{ reporting_period.calendar_start:YYYY-MM-DD }}');
    assert.equal(outlook.date_to, '2026-10-31');
    assert.equal(outlook.mailbox, undefined);
    assert.equal(outlook.sender, undefined);
    assert.equal(app.report.configuration.sources.sales.attachment.mail, 'close_mail');
    assert.equal(app.report.configuration.sources.sales.attachment.output_filename, undefined);
    assert.equal(app.report.configuration.sources.briefing.attachment.output_filename, '{{ run.variant }} - briefing.pdf');
    assert.equal(app.report.configuration.sources.briefing.attachment.fallback_path, undefined);
    await app.click('[aria-label="Configure raw"]');
    const choices = [...app.document.querySelectorAll('[data-field="source"] option')].map((option) => option.value);
    assert.ok(choices.includes('sales'));
    assert.ok(!choices.includes('briefing'));
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('a workbook can publish a chosen filename independently of its asset name', async () => {
  const outputFiles = [{ name: 'review-copy.xlsx', stage: 'sources', asset_id: 'source:sales_pack', path: '/sandbox/output/monthly_sales/2026-10/sources/review-copy.xlsx', url: '/api/output-files/custom', available: true }];
  const app = await openApp(undefined, undefined, undefined, { outputFiles });
  try {
    await app.click('[aria-label="Configure sales_pack"]');
    const filename = app.document.querySelector('[data-field="output_filename"]');
    filename.value = 'review-copy.xlsx';
    filename.dispatchEvent(new app.window.Event('input', { bubbles: true }));
    await app.click('#save');
    await waitFor(() => app.report.configuration.sources.sales_pack.output_filename === 'review-copy.xlsx');
    assert.equal(app.report.configuration.sources.sales_pack.filename_mode, 'custom');
    await app.click('#tab-assets');
    const row = assetRow(app, 'sales_pack');
    assert.equal(row.querySelector('a')?.textContent, 'review-copy.xlsx');
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('Workbook path guidance uses the existing reporting-period date rules', async () => {
  const app = await openApp();
  const path = String.raw`\\server\share\{{ reporting_period.calendar_end:MMDD }}\sales.xlsx`;
  try {
    await app.click('[aria-label="Configure sales_pack"]');
    const field = app.document.querySelector('[data-field="path"]');
    assert.match(field.closest('label').textContent, /\{\{ reporting_period\.calendar_end:MMDD \}\}/);
    assert.match(field.closest('label').textContent, /business_end/);
    assert.match(field.closest('label').textContent, /reporting_period - 1M/);
    await editSetting(app, 'path', path, 'input');
    await app.click('#save');
    assert.equal(app.report.configuration.sources.sales_pack.path, path);
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('direct Excel table workbook path shows the same date guidance', async () => {
  const app = await openApp(undefined, undefined, undefined, { directSourcePath: 'source.xlsx' });
  try {
    await app.click('[aria-label="Configure raw"]');
    const field = app.document.querySelector('[data-field="source_path"]');
    assert.ok(field);
    assert.match(field.closest('label').textContent, /\{\{ reporting_period\.calendar_end:MMDD \}\}/);
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('Assets lists reports first and sources last, even before files are published', async () => {
  const app = await openApp();
  try {
    await app.click('#tab-assets');
    const names = [...app.document.querySelectorAll('#assets-view tbody .table-node strong')]
      .map((cell) => cell.textContent);
    assert.deepEqual(names, ['report', 'summary', 'raw', 'products', 'targets', 'sales_pack']);
  } finally { app.close(); }
});

test('Assets shows and copies the folder containing the finished report', async () => {
  const folder = String.raw`C:\Company Reports\monthly_sales\2026-10\reports`;
  const outputFiles = [{
    name: 'monthly_sales.xlsx', stage: 'reports', asset_id: 'report',
    path: folder + '\\monthly_sales.xlsx', url: '/api/output-files/report',
  }];
  const app = await openApp(undefined, undefined, undefined, { outputFiles });
  try {
    const copied = [];
    Object.defineProperty(app.window.navigator, 'clipboard', {
      value: { async writeText(value) { copied.push(value); } },
    });
    await app.click('#tab-assets');
    assert.ok(app.document.querySelector('#assets-view header').textContent.includes(folder));
    await app.click('#assets-view header button');
    assert.deepEqual(copied, [folder]);
    assert.match(app.document.querySelector('.toast').textContent, /copied/i);
  } finally { app.close(); }
});

test('Assets distinguishes the latest partial publication from the last complete workbook', async () => {
  const complete = { name: 'monthly_sales.xlsx', stage: 'reports', asset_id: 'report',
    path: '/exports/monthly_sales.xlsx', url: '/api/output-files/complete', available: true };
  const partial = { ...complete, name: 'monthly_sales.partial.xlsx', path: '/exports/monthly_sales.partial.xlsx',
    url: '/api/output-files/partial', partial: true };
  for (const outputFiles of [[partial, complete], [partial]]) {
    const app = await openApp(undefined, undefined, undefined, { outputFiles });
    try {
      await app.click('#tab-assets');
      const row = app.document.querySelector('#assets-view tbody tr');
      assert.match(row.textContent, /Latest partial workbook/);
      assert.doesNotMatch(row.textContent, /No file yet/);
      assert.equal(row.querySelector('a[href="/api/output-files/partial"]').textContent, partial.name);
      assert.equal(row.textContent.includes('Last complete workbook'), outputFiles.length === 2);
      assert.equal(row.querySelectorAll('a[download]').length, outputFiles.length);
    } finally { app.close(); }
  }
});

test('Assets opens a workbook by clicking its filename and retains a download link', async () => {
  const outputFiles = [{
    name: 'monthly_sales.xlsx', stage: 'reports', asset_id: 'report',
    path: '/sandbox/output/monthly_sales/2026-10/reports/monthly_sales.xlsx',
    open_path: String.raw`\\fileserver\finance\2026-10\monthly_sales.xlsx`,
    url: '/api/output-files/report', open_url: '/api/output-files/report/open', available: true,
  }];
  const app = await openApp(undefined, undefined, undefined, { outputFiles });
  try {
    await app.click('#tab-assets');
    const row = [...app.document.querySelectorAll('#assets-view tbody tr')]
      .find((row) => row.textContent.includes('monthly_sales.xlsx'));
    const open = [...row.querySelectorAll('button')]
      .find((button) => button.textContent === 'monthly_sales.xlsx');
    assert.ok(open);
    assert.equal(open.title, outputFiles[0].open_path);
    open.click();
    await waitFor(() => app.document.querySelector('.toast')?.textContent.includes('workbook is unavailable'));
    assert.ok(app.calls.some(({ url, options }) => url === outputFiles[0].open_url && options.method === 'POST'));
    const download = row.querySelector('a[download]');
    assert.equal(download.getAttribute('href'), outputFiles[0].url);
    assert.equal(download.textContent, 'Download');
  } finally { app.close(); }
});

test('Assets copies the exact folder for each file across legacy and shared locations', async () => {
  const reportFolder = String.raw`\\fileserver\team\output\shared\monthly_sales\2026-10\reports`;
  const outputFiles = [
    {
      name: 'monthly_sales.xlsx', stage: 'reports', asset_id: 'report',
      path: reportFolder + '\\monthly_sales.xlsx', url: '/api/output-files/report',
    },
    {
      name: 'raw.xlsx', stage: 'inputs', legacy: true,
      path: 'resources/monthly_sales/inputs/2026-10/raw.xlsx', url: '/files/raw.xlsx',
    },
  ];
  const app = await openApp(undefined, undefined, undefined, { outputFiles });
  try {
    const copied = [];
    Object.defineProperty(app.window.navigator, 'clipboard', {
      value: { async writeText(value) { copied.push(value); } },
    });
    await app.click('#tab-assets');
    const buttons = app.document.querySelectorAll('#assets-view tbody button');
    assert.equal(buttons.length, 2);
    for (const button of buttons) button.click();
    await tick();
    assert.deepEqual(copied, [reportFolder, '/sandbox/resources/monthly_sales/inputs/2026-10']);
  } finally { app.close(); }
});

test('a date-named report has a preview and a downloadable published file', async () => {
  const name = 'Sales_2026-10-30.xlsx';
  const outputFiles = [{
    name, stage: 'reports', asset_id: 'report',
    path: '/sandbox/output/monthly_sales/2026-10/reports/' + name,
    url: '/api/output-files/dated-report', available: true,
  }];
  const app = await openApp(undefined, undefined, undefined, { outputFiles });
  try {
    await app.click('[aria-label="Configure report"]');
    const expression = 'Sales_{{ reporting_period.business_end:YYYY-MM-DD }}.xlsx';
    assert.ok(app.byId('inspector').textContent.includes('Report_{{ reporting_period.business_end:YYYY-MM-DD }}.xlsx'));
    await editSetting(app, 'output_filename', expression, 'input');
    await waitFor(() => app.document.querySelector('[data-output-filename-preview]')?.textContent.includes(name));
    await app.click('#save');
    await waitFor(() => app.report.configuration.steps.report.output_filename === expression);
    await app.click('#tab-assets');
    assert.equal(app.document.querySelector('#assets-view a[href="/api/output-files/dated-report"]')?.textContent, name);
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('Assets view finds a date-named original source copy by asset identity', async () => {
  const outputFiles = [{
    name: 'sales_1031.xlsx', stage: 'sources', asset_id: 'source:sales_pack',
    path: '/sandbox/output/monthly_sales/2026-10/sources/sales_1031.xlsx',
    url: '/api/output-files/date-source', available: true,
  }];
  const app = await openApp(undefined, undefined, undefined, { outputFiles });
  try {
    await app.click('[aria-label="Configure sales_pack"]');
    await editSetting(app, 'path', 'sales_{{ reporting_period.calendar_end:MMDD }}.xlsx', 'input');
    await editSetting(app, 'filename_mode', 'original');
    await app.click('#save');
    await app.click('#tab-assets');
    const row = assetRow(app, 'sales_pack');
    assert.equal(row.querySelector('a')?.textContent, 'sales_1031.xlsx');
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('Assets view shows the most recently published date-named source copy', async () => {
  const outputFiles = [
    {
      name: 'sales_1029.xlsx', stage: 'sources', asset_id: 'source:sales_pack',
      path: '/sandbox/output/monthly_sales/2026-10/sources/sales_1029.xlsx',
      url: '/api/output-files/older-date-source', available: true, published_at: 1,
    },
    {
      name: 'sales_1031.xlsx', stage: 'sources', asset_id: 'source:sales_pack',
      path: '/sandbox/output/monthly_sales/2026-10/sources/sales_1031.xlsx',
      url: '/api/output-files/newer-date-source', available: true, published_at: 2,
    },
  ];
  const app = await openApp(undefined, undefined, undefined, { outputFiles });
  try {
    await app.click('[aria-label="Configure sales_pack"]');
    await editSetting(app, 'path', 'sales_{{ reporting_period.calendar_end:MMDD }}.xlsx', 'input');
    await editSetting(app, 'filename_mode', 'original');
    await app.click('#save');
    await app.click('#tab-assets');
    const row = assetRow(app, 'sales_pack');
    assert.equal(row.querySelector('a')?.textContent, 'sales_1031.xlsx');
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('Assets view does not use a stale filename when only the source folder has a date', async () => {
  const outputFiles = [{
    name: 'old.xlsx', stage: 'sources', asset_id: 'source:sales_pack',
    path: '/sandbox/output/monthly_sales/2026-10/sources/old.xlsx',
    url: '/api/output-files/old-source', available: true, published_at: 1,
  }];
  const app = await openApp(undefined, undefined, undefined, { outputFiles });
  try {
    await app.click('[aria-label="Configure sales_pack"]');
    await editSetting(app, 'path', 'incoming/{{ reporting_period.calendar_end:MMDD }}/current.xlsx', 'input');
    await editSetting(app, 'filename_mode', 'original');
    await app.click('#save');
    await app.click('#tab-assets');
    const row = assetRow(app, 'sales_pack');
    assert.equal(row.querySelector('a'), null);
    assert.match(row.textContent, /No file yet/);
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('a running workbook source says it is getting the file', async () => {
  const app = await openApp();
  try {
    await app.click('#run');
    await waitFor(() => app.runs.length === 1);
    app.runs[0].status = 'RUNNING';
    app.runs[0].nodes = { 'source:sales_pack': 'RUNNING' };
    await app.poll();
    assert.match(app.document.querySelector('[data-node="source:sales_pack"] .node-state').textContent, /Getting file/);
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('Cancel run stays available while busy and stale polls cannot undo cancellation', async () => {
  const app = await openApp();
  try {
    await app.click('#run');
    await waitFor(() => app.runs.length === 1);
    assert.ok(app.byId('cancel-run'), 'An active run needs a cancellation action');
    assert.equal(app.byId('cancel-run').disabled, false);
    app.delayNextRuns();
    const poll = app.poll();
    await waitFor(() => app.hasPendingRuns);
    await app.click('#cancel-run');
    app.releaseRuns();
    await poll;
    assert.match(app.document.body.textContent, /Canceling/);
    assert.equal(app.byId('run').disabled, true);
    assert.equal(app.byId('cancel-run').disabled, true);
    assert.equal(app.calls.filter(({ url }) => url.endsWith('/cancel')).length, 1);
    app.runs[0].status = 'CANCELED';
    await app.poll();
    assert.equal(app.byId('run').disabled, false);
  } finally { app.close(); }
});

test('an unconfirmed cancellation offers an explicit retry while execution stays blocked', async () => {
  const app = await openApp();
  try {
    await app.click('#run');
    await waitFor(() => app.runs.length === 1);
    app.runs[0].status = 'CANCELING';
    app.runs[0].cancel_error = 'Cancellation is not confirmed. Retry cancel.';
    app.runs[0].engine_warning = app.runs[0].cancel_error;
    await app.poll();
    assert.equal(app.byId('run').disabled, true);
    assert.equal(app.byId('cancel-run').disabled, false);
    assert.match(app.byId('cancel-run').textContent, /Retry cancel/);
  } finally { app.close(); }
});

test('an input rebuild requirement is explained without offering report-conflict actions', async () => {
  const app = await openApp(undefined, undefined, undefined, { upstreamError: true });
  try {
    await app.click('[aria-label="Configure summary"]');
    await app.click('#run-asset');
    await waitFor(() => app.byId('notice')?.textContent.includes('raw'));
    assert.equal(app.byId('reload-report'), null);
    assert.equal(app.runs.length, 0);
  } finally { app.close(); }
});

test('compiled Angular components preserve editing, connections, saving, and asset views', async () => {
  const app = await openApp();
  try {
    assert.equal(app.document.querySelectorAll('.edge').length, 5);
    await app.click('#tab-assets');
    assert.equal(app.byId('assets-view').querySelectorAll('tbody tr').length, 6);
    await app.click('#tab-workflow');
    await app.click('[aria-label="Configure summary"]');
    const sql = app.byId('model-sql');
    sql.value = 'select 42 as total';
    sql.dispatchEvent(new app.window.Event('input', { bubbles: true }));
    const dependency = app.document.querySelector('[data-dependency="products"]');
    dependency.click();
    await tick();
    assert.equal(app.document.querySelectorAll('.edge').length, 6);
    const cycle = app.document.querySelector('[data-dependency="report"]');
    cycle.click();
    await tick();
    assert.match(app.byId('notice').textContent, /cycle/);
    assert.equal(cycle.checked, false);
    await app.click('#save');
    await waitFor(() => !app.byId('save').disabled);
    assert.equal(app.report.sql.summary, 'select 42 as total');
    assert.deepEqual(app.report.configuration.steps.summary.depends_on, ['raw', 'products']);
    assert.equal(app.byId('draft-state').textContent, 'All changes saved');
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('renaming a SQL asset preserves its position, SQL draft, and connected steps on save', async () => {
  const app = await openApp();
  try {
    await app.click('[aria-label="Configure summary"]');
    const position = app.document.querySelector('[data-node="summary"]').style.cssText;
    const sql = app.byId('model-sql');
    sql.value = 'select 42 as total';
    sql.dispatchEvent(new app.window.Event('input', { bubbles: true }));
    await app.click('#rename-node');
    assert.equal(app.byId('new-name').value, 'summary');
    app.byId('new-name').value = 'regional_summary';
    app.byId('new-name').dispatchEvent(new app.window.Event('input', { bubbles: true }));
    app.byId('name-form').dispatchEvent(new app.window.Event('submit', { bubbles: true, cancelable: true }));
    await waitFor(() => app.document.querySelector('[data-node="regional_summary"]'));
    assert.equal(app.document.querySelector('[data-node="regional_summary"]').style.cssText, position);
    assert.equal(app.byId('inspector').querySelector('header strong').textContent, 'regional_summary');
    assert.equal(app.byId('model-sql').value, 'select 42 as total');
    assert.match(app.document.querySelector('[data-model-reference]').textContent, /SQL model.*summary/);
    await app.click('#save');
    await waitFor(() => app.report.configuration.steps.regional_summary);
    assert.equal(app.report.configuration.steps.summary, undefined);
    assert.equal(app.report.configuration.steps.regional_summary.dbt_model, 'summary');
    assert.equal(app.report.configuration.steps.regional_summary.target_table, undefined);
    assert.deepEqual(app.report.configuration.steps.report.depends_on, ['regional_summary']);
    assert.equal(app.report.sql.regional_summary, 'select 42 as total');
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('SQL model and dbt project fields live in collapsed Advanced settings', async () => {
  const app = await openApp();
  try {
    await app.click('[aria-label="Configure summary"]');
    const advanced = app.document.querySelector('[data-group="sql-advanced"]');
    assert.ok(advanced);
    assert.equal(advanced.open, false);
    assert.ok(app.byId('model-sql'));
    assert.equal(advanced.contains(app.byId('model-sql')), false);
    const destination = app.document.querySelector('[data-field="target_table"]');
    assert.ok(destination);
    assert.equal(destination.value, '');
    assert.equal(advanced.contains(destination), false);
    assert.match(destination.closest('label').textContent, /dbt configuration chooses/i);
    assert.equal(advanced.querySelector('[data-field="dbt_model"]').value, 'summary');
    assert.equal(advanced.querySelector('[data-field="project_dir"]').value, 'dbt');
    assert.equal(app.document.querySelector('[data-model-reference]'), null);
    await app.poll();
    assert.equal(advanced.open, false);
    await app.click('[data-group="sql-advanced"] summary');
    assert.equal(advanced.open, true);
    await editSetting(app, 'dbt_model', 'alternate_summary', 'input');
    await editSetting(app, 'project_dir', 'custom_dbt', 'input');
    await app.click('#save');
    assert.equal(app.report.configuration.steps.summary.dbt_model, 'alternate_summary');
    assert.equal(app.report.configuration.steps.summary.project_dir, 'custom_dbt');
    assert.match(app.document.querySelector('[data-model-reference]').textContent, /alternate_summary/);
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('Excel settings copy date, quarter and variant expressions', async () => {
  const app = await openApp();
  try {
    let copied;
    Object.defineProperty(app.window.navigator, 'clipboard', {
      value: { writeText: async text => { copied = text; } },
    });
    await app.click('[aria-label="Configure report"]');
    await app.click('[data-run-expressions] summary');
    const buttons = [...app.document.querySelectorAll('[data-run-expressions] button')];
    for (const expression of ['{{ run.variant }}', '{{ run.period.calendar_end | date("MMMM D, YYYY") }}',
      '{{ run.quarter.label }}', '{{ run.previous_quarter.label }}']) {
      const button = buttons.find(item => item.querySelector('code').textContent === expression);
      assert.ok(button, expression);
      button.click();
      await tick();
      assert.equal(copied, expression);
    }
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('Workbook references follow a rename and warn only direct consumers', async () => {
  const book = fixture().configuration.steps.report;
  const app = await openApp(undefined, undefined, undefined, { extraSteps: {
    audit: { ...book, output_filename: 'audit.xlsx' },
    other: { ...book, depends_on: ['products'], output_filename: 'other.xlsx' },
  } });
  try {
    await app.click('[aria-label="Configure report"]');
    const panel = () => app.document.querySelector('[aria-label="Available tables"]');
    assert.match(panel().textContent, /for row in data.summary/);
    await app.click('[aria-label="Configure summary"]');
    await app.click('#rename-node');
    await app.click('#name-dialog button.secondary');
    assert.ok(app.document.querySelector('[data-node="summary"]'));
    await app.click('#rename-node');
    app.byId('new-name').value = 'regional_sales';
    app.byId('new-name').dispatchEvent(new app.window.Event('input', { bubbles: true }));
    await tick();
    const warning = app.byId('name-dialog').textContent;
    assert.match(warning, /data.summary.*data.regional_sales/s);
    assert.match(warning, /report, audit/);
    assert.doesNotMatch(warning, /other/);
    app.byId('name-form').dispatchEvent(new app.window.Event('submit', { bubbles: true, cancelable: true }));
    await waitFor(() => app.document.querySelector('[data-node="regional_sales"]'));
    await app.click('[aria-label="Configure report"]');
    assert.match(panel().textContent, /for row in data.regional_sales/);
    await app.click('#save');
    assert.deepEqual(app.report.configuration.steps.audit.depends_on, ['regional_sales']);
    assert.equal(app.report.configuration.steps.regional_sales.dbt_model, 'summary');
    assert.equal(app.report.sql.regional_sales, 'select * from inputs.sales');
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('Workbook references hide private names and block ambiguous data destinations', async () => {
  const app = await openApp();
  try {
    await app.click('[aria-label="Configure summary"]');
    await editSetting(app, 'target_table', 'data.sales', 'input');
    await app.click('[aria-label="Configure report"]');
    const panel = () => app.document.querySelector('[aria-label="Available tables"]');
    assert.match(panel().textContent, /data.sales.*data.summary/s);
    assert.equal(panel().querySelector('[data-copy-expression]'), null);
    await app.click('#save');
    assert.match(app.byId('notice').textContent, /data.sales/);
    await app.click('[aria-label="Configure summary"]');
    await editSetting(app, 'target_table', 'processed.summary', 'input');
    await app.click('#rename-node');
    app.byId('new-name').value = '_internal';
    app.byId('new-name').dispatchEvent(new app.window.Event('input', { bubbles: true }));
    app.byId('name-form').dispatchEvent(new app.window.Event('submit', { bubbles: true, cancelable: true }));
    await waitFor(() => app.document.querySelector('[data-node="_internal"]'));
    await app.click('[aria-label="Configure report"]');
    assert.match(panel().textContent, /private/i);
    assert.equal(panel().querySelector('[data-copy-expression]'), null);
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('SQL destination accepts a schema.table name and stays fixed when the asset is renamed', async () => {
  const app = await openApp();
  try {
    await app.click('[aria-label="Configure summary"]');
    await editSetting(app, 'target_table', 'somePreheader.table_name', 'input');
    await app.click('#rename-node');
    app.byId('new-name').value = 'renamed_summary';
    app.byId('new-name').dispatchEvent(new app.window.Event('input', { bubbles: true }));
    app.byId('name-form').dispatchEvent(new app.window.Event('submit', { bubbles: true, cancelable: true }));
    await waitFor(() => app.document.querySelector('[data-node="renamed_summary"]'));
    assert.equal(app.document.querySelector('[data-field="target_table"]').value, 'somePreheader.table_name');
    await app.click('#save');
    assert.equal(app.report.configuration.steps.renamed_summary.target_table, 'somePreheader.table_name');
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('SQL destination rejects malformed names before saving', async () => {
  const app = await openApp();
  try {
    await app.click('[aria-label="Configure summary"]');
    await editSetting(app, 'target_table', 'processed.bad-name', 'input');
    assert.equal(app.document.querySelector('[data-field="target_table"]').getAttribute('aria-invalid'), 'true');
    assert.match(app.byId('notice').textContent, /schema\.table/i);
    await app.click('#save');
    assert.equal(app.calls.filter(({ options }) => options.method === 'PUT').length, 0);
    assert.match(app.byId('notice').textContent, /highlighted settings/i);
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('SQL destination rejects a case-insensitive collision with an Excel destination', async () => {
  const app = await openApp();
  try {
    await app.click('[aria-label="Configure summary"]');
    await editSetting(app, 'target_table', 'INPUTS.SALES', 'input');
    assert.equal(app.document.querySelector('[data-field="target_table"]').getAttribute('aria-invalid'), 'true');
    assert.match(app.byId('notice').textContent, /already used by raw/i);
    await app.click('#save');
    assert.equal(app.calls.filter(({ options }) => options.method === 'PUT').length, 0);
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('moving the other destination away accepts a previously colliding SQL draft', async () => {
  const app = await openApp();
  try {
    await app.click('[aria-label="Configure summary"]');
    await editSetting(app, 'target_table', 'INPUTS.SALES', 'input');
    assert.equal(app.document.querySelector('[data-field="target_table"]').getAttribute('aria-invalid'), 'true');
    await app.click('[aria-label="Configure raw"]');
    await editSetting(app, 'target_table', 'inputs.renamed_sales', 'input');
    await app.click('[aria-label="Configure summary"]');
    const destination = app.document.querySelector('[data-field="target_table"]');
    assert.equal(destination.value, 'INPUTS.SALES');
    assert.equal(destination.getAttribute('aria-invalid'), 'false');
    await app.click('#save');
    assert.equal(app.report.configuration.steps.raw.target_table, 'inputs.renamed_sales');
    assert.equal(app.report.configuration.steps.summary.target_table, 'INPUTS.SALES');
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('SQL destination rejects a case-insensitive collision with another SQL destination', async () => {
  const app = await openApp();
  try {
    await app.click('[aria-label="Configure summary"]');
    await editSetting(app, 'target_table', 'processed.summary', 'input');
    await app.click('#add-step');
    await app.click('[data-add="dbt_table"]');
    app.byId('new-name').value = 'overview';
    app.byId('new-name').dispatchEvent(new app.window.Event('input', { bubbles: true }));
    app.byId('name-form').dispatchEvent(new app.window.Event('submit', { bubbles: true, cancelable: true }));
    await waitFor(() => app.document.querySelector('[data-node="overview"]'));
    await editSetting(app, 'target_table', 'Processed.SUMMARY', 'input');
    assert.equal(app.document.querySelector('[data-field="target_table"]').getAttribute('aria-invalid'), 'true');
    assert.match(app.byId('notice').textContent, /already used by summary/i);
    await app.click('#save');
    assert.equal(app.calls.filter(({ options }) => options.method === 'PUT').length, 0);
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('an external dbt project explains why its SQL editor is unavailable', async () => {
  const app = await openApp();
  try {
    const report = app.reports.get('local/monthly_sales');
    report.configuration.steps.summary.project_dir = '../external_dbt';
    delete report.sql.summary;
    await app.click('[data-report="monthly_sales"]');
    await app.click('[aria-label="Configure summary"]');
    const sql = app.byId('model-sql');
    assert.equal(sql.disabled, true);
    assert.match(sql.closest('label').textContent, /cannot be edited here.*dbt project/i);
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('adding a SQL asset rejects an existing model name after its asset was renamed', async () => {
  const app = await openApp();
  try {
    await app.click('[aria-label="Configure summary"]');
    await app.click('#rename-node');
    app.byId('new-name').value = 'regional_summary';
    app.byId('new-name').dispatchEvent(new app.window.Event('input', { bubbles: true }));
    app.byId('name-form').dispatchEvent(new app.window.Event('submit', { bubbles: true, cancelable: true }));
    await waitFor(() => app.document.querySelector('[data-node="regional_summary"]'));

    await app.click('#add-step');
    await app.click('[data-add="dbt_table"]');
    app.byId('new-name').value = 'summary';
    app.byId('new-name').dispatchEvent(new app.window.Event('input', { bubbles: true }));
    app.byId('name-form').dispatchEvent(new app.window.Event('submit', { bubbles: true, cancelable: true }));
    assert.equal(app.byId('name-dialog').open, true);
    assert.match(app.byId('new-name').validationMessage, /SQL model.*already/i);
    assert.equal(app.document.querySelector('[data-node="summary"]'), null);
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('a new report SQL asset starts from its first imported table', async () => {
  const app = await openApp();
  try {
    await app.click('#create-report');
    app.byId('new-name').value = 'fresh_report';
    app.byId('new-name').dispatchEvent(new app.window.Event('input', { bubbles: true }));
    app.byId('name-form').dispatchEvent(new app.window.Event('submit', { bubbles: true, cancelable: true }));
    await waitFor(() => app.document.querySelector('[data-report="fresh_report"].active'));

    await app.click('#add-step');
    await app.click('[data-add="dbt_table"]');
    app.byId('new-name').value = 'overview';
    app.byId('new-name').dispatchEvent(new app.window.Event('input', { bubbles: true }));
    app.byId('name-form').dispatchEvent(new app.window.Event('submit', { bubbles: true, cancelable: true }));
    await waitFor(() => app.document.querySelector('[data-node="overview"]'));
    assert.equal(app.byId('model-sql').value, 'select *\nfrom inputs.data\n');
    const destination = app.document.querySelector('[data-field="target_table"]');
    assert.equal(destination.value, 'processed.overview');
    assert.equal(app.document.querySelector('[data-group="sql-advanced"]').contains(destination), false);
    await app.click('#save');
    assert.equal(app.report.configuration.steps.overview.dbt_model, 'overview');
    assert.equal(app.report.configuration.steps.overview.target_table, 'processed.overview');
    assert.equal(app.report.configuration.steps.overview.project_dir, undefined);
    assert.deepEqual(app.report.configuration.steps.overview.depends_on, ['raw']);
    assert.equal(app.report.sql.overview, 'select *\nfrom inputs.data\n');
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('a SQL asset without imports keeps an empty dependency list', async () => {
  const app = await openApp();
  try {
    await app.click('#create-report');
    app.byId('new-name').value = 'empty_import_report';
    app.byId('new-name').dispatchEvent(new app.window.Event('input', { bubbles: true }));
    app.byId('name-form').dispatchEvent(new app.window.Event('submit', { bubbles: true, cancelable: true }));
    await waitFor(() => app.document.querySelector('[data-report="empty_import_report"].active'));
    await app.click('[aria-label="Configure raw"]');
    await app.click('#delete-node');

    await app.click('#add-step');
    await app.click('[data-add="dbt_table"]');
    app.byId('new-name').value = 'overview';
    app.byId('new-name').dispatchEvent(new app.window.Event('input', { bubbles: true }));
    app.byId('name-form').dispatchEvent(new app.window.Event('submit', { bubbles: true, cancelable: true }));
    await waitFor(() => app.document.querySelector('[data-node="overview"]'));
    assert.equal(app.byId('model-sql').value, 'select *\nfrom inputs.data\n');
    await app.click('#save');
    assert.deepEqual(app.report.configuration.steps.overview.depends_on, []);
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('renaming a workbook rewrites extraction sources while retaining its previous saved filename', async () => {
  const app = await openApp();
  try {
    await app.click('[aria-label="Configure sales_pack"]');
    await app.click('#rename-node');
    app.byId('new-name').value = 'incoming_pack';
    app.byId('new-name').dispatchEvent(new app.window.Event('input', { bubbles: true }));
    app.byId('name-form').dispatchEvent(new app.window.Event('submit', { bubbles: true, cancelable: true }));
    await waitFor(() => app.document.querySelector('[data-node="source:incoming_pack"]'));
    await app.click('#save');
    await waitFor(() => app.report.configuration.sources.incoming_pack);
    assert.equal(app.report.configuration.sources.sales_pack, undefined);
    assert.equal(app.report.configuration.sources.incoming_pack.output_filename, 'sales_pack.xlsx');
    assert.equal(app.report.configuration.sources.incoming_pack.filename_mode, 'custom');
    assert.equal(app.report.configuration.steps.raw.source, 'incoming_pack');
    assert.equal(app.report.configuration.steps.products.source, 'incoming_pack');
    assert.equal(app.report.configuration.steps.targets.source, 'incoming_pack');
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('rename rejects duplicates, allows no-op, and keeps invalid field drafts attached', async () => {
  const app = await openApp();
  try {
    await app.click('[aria-label="Configure summary"]');
    await app.click('#rename-node');
    app.byId('name-form').dispatchEvent(new app.window.Event('submit', { bubbles: true, cancelable: true }));
    await tick();
    assert.equal(app.byId('draft-state').textContent, 'All changes saved');
    assert.equal(app.byId('name-dialog'), null);

    await app.click('#rename-node');
    app.byId('new-name').value = 'RAW';
    app.byId('new-name').dispatchEvent(new app.window.Event('input', { bubbles: true }));
    app.byId('name-form').dispatchEvent(new app.window.Event('submit', { bubbles: true, cancelable: true }));
    await tick();
    assert.ok(app.byId('name-dialog'));
    assert.ok(app.document.querySelector('[data-node="summary"]'));
    await app.click('#name-dialog .dialog-actions button[type="button"]');

    await app.click('[aria-label="Configure raw"]');
    const columns = app.document.querySelector('[data-field="columns"]');
    columns.value = 'invalid json';
    columns.dispatchEvent(new app.window.Event('change', { bubbles: true }));
    await app.click('#rename-node');
    app.byId('new-name').value = 'raw_rows';
    app.byId('new-name').dispatchEvent(new app.window.Event('input', { bubbles: true }));
    app.byId('name-form').dispatchEvent(new app.window.Event('submit', { bubbles: true, cancelable: true }));
    await waitFor(() => app.document.querySelector('[data-node="raw_rows"]'));
    const restored = app.document.querySelector('[data-field="columns"]');
    assert.equal(restored.value, 'invalid json');
    assert.equal(restored.getAttribute('aria-invalid'), 'true');
    await app.click('#save');
    assert.match(app.byId('notice').textContent, /highlighted settings/);
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('invalid JSON drafts survive node changes and prevent saving until corrected', async () => {
  const app = await openApp();
  try {
    const input = app.document.querySelector('[data-field="columns"]');
    input.value = 'invalid json';
    input.dispatchEvent(new app.window.Event('change', { bubbles: true }));
    await app.click('[aria-label="Configure summary"]');
    await app.click('[aria-label="Configure raw"]');
    const restored = app.document.querySelector('[data-field="columns"]');
    assert.equal(restored.value, 'invalid json');
    assert.equal(restored.getAttribute('aria-invalid'), 'true');
    await app.click('#save');
    assert.match(app.byId('notice').textContent, /highlighted settings/);
    assert.ok(!app.calls.some((call) => call.options.method === 'PUT'));
    restored.value = '["region"]';
    restored.dispatchEvent(new app.window.Event('change', { bubbles: true }));
    await app.click('#save');
    await waitFor(() => !app.byId('save').disabled);
    assert.deepEqual(app.report.configuration.steps.raw.columns, ['region']);
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

async function editSetting(app, key, value, eventType = 'change') {
  const field = app.document.querySelector(`[data-field="${key}"]`);
  assert.ok(field, `Expected the ${key} setting to be visible`);
  field.value = value;
  field.dispatchEvent(new app.window.Event(eventType, { bubbles: true }));
  await tick();
}

test('Body rules stays expanded through routine polling before a marker is selected', async () => {
  const app = await openApp();
  try {
    const body = app.document.querySelector('[data-group="body"]');
    assert.equal(body.open, false);
    await app.click('[data-group="body"] summary');
    assert.equal(body.open, true);
    await app.poll();
    assert.equal(body.open, true);
    await app.click('[data-group="body"] summary');
    await app.poll();
    assert.equal(body.open, false);
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('Excel extraction and body controls occupy separate disclosures', async () => {
  const app = await openApp();
  try {
    const extraction = app.document.querySelector('[data-group="extraction"]');
    const body = app.document.querySelector('[data-group="body"]');
    assert.ok(extraction);
    assert.ok(body);
    assert.equal(extraction.open, true);
    assert.equal(body.open, false);
    assert.match(extraction.querySelector('summary').textContent, /How to extract.*Column headers/);
    assert.match(body.querySelector('summary').textContent, /Body rules.*After blank rows/);
    assert.ok(extraction.querySelector('[data-field="columns"]'));
    assert.ok(body.querySelector('[data-field="stop_body"]'));
    for (const key of ['source', 'sheet', 'target_table', 'column_types']) {
      const field = app.document.querySelector(`[data-field="${key}"]`);
      assert.ok(field);
      assert.equal(extraction.contains(field) || body.contains(field), false);
    }

    await app.click('[data-group="body"] summary');
    assert.equal(body.open, true);
    await app.poll();
    assert.equal(body.open, true, 'Routine polling must not collapse an opened body rules section');
    await editSetting(app, 'stop_body', 'stop_before');
    await editSetting(app, 'stop_before', 'END', 'input');
    await editSetting(app, 'marker_header', 'region');
    assert.match(body.querySelector('summary').textContent, /Stop before marker/);
    await app.click('[aria-label="Configure products"]');
    assert.equal(app.document.querySelector('[data-group="body"]').open, false);
    await app.click('[aria-label="Configure raw"]');
    assert.equal(app.document.querySelector('[data-group="body"]').open, true);
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('Excel named workbook source and worksheet share a layout row', async () => {
  const app = await openApp();
  try {
    const row = app.document.querySelector('.excel-source-row');
    assert.ok(row);
    assert.deepEqual([...row.querySelectorAll('[data-field]')].map((field) => field.dataset.field), ['source', 'sheet']);
    assert.equal(app.window.getComputedStyle(row).display, 'grid');
    const destination = app.document.querySelector('[data-field="target_table"]');
    assert.ok(destination);
    assert.equal(row.contains(destination), false);
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('Excel direct workbook path stays full width', async () => {
  const app = await openApp(undefined, undefined, undefined, { directSourcePath: 'source.xlsx' });
  try {
    const path = app.document.querySelector('[data-field="source_path"]');
    assert.ok(path);
    assert.equal(app.document.querySelector('[data-field="source"]'), null);
    assert.equal(path.closest('.excel-source-row'), null);
    assert.equal(app.window.getComputedStyle(path).width, '100%');
    assert.ok(app.document.querySelector('[data-field="sheet"]'));
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('Excel extraction summary tracks the method and selected header count', async () => {
  const app = await openApp();
  try {
    const summary = () => app.document.querySelector('[data-group="extraction"] summary').textContent;
    assert.match(summary(), /How to extract.*Column headers.*\b2\b/);
    await editSetting(app, 'columns', '["region", "sales", "profit"]');
    assert.match(summary(), /How to extract.*Column headers.*\b3\b/);
    await editSetting(app, 'extraction_mode', 'table_name');
    assert.match(summary(), /How to extract.*Excel Table/);
    assert.doesNotMatch(summary(), /\b3\b/);
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('Excel column headers editor grows with content and extraction can be collapsed manually', async () => {
  const app = await openApp();
  try {
    const columns = app.document.querySelector('[data-field="columns"]');
    assert.ok(columns);
    Object.defineProperty(columns, 'scrollHeight', { configurable: true, value: 260 });
    columns.value = JSON.stringify(Array.from({ length: 12 }, (_, index) => `column_${index}`));
    columns.dispatchEvent(new app.window.Event('input', { bubbles: true }));
    await waitFor(() => parseFloat(columns.style.height) >= 260);
    const extraction = app.document.querySelector('[data-group="extraction"]');
    await app.click('[data-group="extraction"] summary');
    assert.equal(extraction.open, false);
    await app.poll();
    assert.equal(app.document.querySelector('[data-group="extraction"]').open, false);
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('Excel column type overrides live in Advanced settings and reveal invalid drafts', async () => {
  const app = await openApp();
  try {
    const advanced = app.document.querySelector('[data-group="excel-advanced"]');
    assert.ok(advanced);
    assert.equal(advanced.open, false);
    assert.match(advanced.querySelector('summary').textContent, /Advanced settings.*No overrides/i);
    assert.ok(advanced.querySelector('[data-field="column_types"]'));
    const destination = app.document.querySelector('[data-field="target_table"]');
    assert.ok(destination);
    assert.equal(advanced.contains(destination), false);

    await app.click('[data-group="excel-advanced"] summary');
    await editSetting(app, 'column_types', '{"sales":"DOUBLE"}');
    assert.match(advanced.querySelector('summary').textContent, /1 override/i);
    await editSetting(app, 'column_types', 'invalid json');
    assert.equal(advanced.querySelector('[data-field="column_types"]').getAttribute('aria-invalid'), 'true');
    await app.click('[data-group="excel-advanced"] summary');
    await app.click('[aria-label="Configure products"]');
    await app.click('[aria-label="Configure raw"]');
    const restored = app.document.querySelector('[data-group="excel-advanced"]');
    assert.equal(restored.open, true);
    assert.equal(restored.querySelector('[data-field="column_types"]').value, 'invalid json');
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('Advanced settings identifies templated column type overrides', async () => {
  const app = await openApp(undefined, undefined, undefined, { templatedColumnTypes: '{{ overrides }}' });
  try {
    const advanced = app.document.querySelector('[data-group="excel-advanced"]');
    assert.match(advanced.querySelector('summary').textContent, /Dynamic overrides/i);
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});
test('blank row count is editable, validated, and saved for column header extraction', async () => {
  const app = await openApp();
  try {
    await app.click('[data-group="body"] summary');
    const mode = app.document.querySelector('[data-field="stop_body"]');
    assert.equal(mode.value, 'default');
    assert.match(mode.selectedOptions[0].textContent, /After blank rows/);
    const count = app.document.querySelector('[data-field="blank_rows"]');
    assert.equal(count.type, 'number');
    assert.equal(count.value, '2');
    await editSetting(app, 'blank_rows', '0', 'input');
    await app.click('#save');
    assert.match(app.byId('notice').textContent, /highlighted settings/);
    assert.equal(app.calls.filter(({ options }) => options.method === 'PUT').length, 0);

    await editSetting(app, 'blank_rows', '3', 'input');
    await app.click('#save');
    assert.equal(app.report.configuration.steps.raw.blank_rows, 3);
    await app.click('[data-report="monthly_sales"]');
    assert.equal(app.document.querySelector('[data-field="blank_rows"]').value, '3');

    await editSetting(app, 'stop_body', 'stop_before');
    await editSetting(app, 'stop_before', 'END', 'input');
    await editSetting(app, 'marker_header', 'region');
    await app.click('#save');
    assert.equal(app.report.configuration.steps.raw.blank_rows, undefined);
    await editSetting(app, 'stop_body', 'default');
    assert.equal(app.document.querySelector('[data-field="blank_rows"]').value, '3');
    await app.click('#save');
    assert.equal(app.report.configuration.steps.raw.blank_rows, 3);
    assert.equal(app.report.configuration.steps.raw.stop_before, undefined);
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('Excel body stop modes save one marker with its selected header and reload unchanged', async () => {
  const app = await openApp();
  try {
    const puts = () => app.calls.filter(({ options }) => options.method === 'PUT');
    const expected = {
      type: 'excel_table', source: 'sales_pack', sheet: 'Sales', columns: ['region', 'sales'], target_table: 'inputs.sales',
    };
    const mode = app.document.querySelector('[data-field="stop_body"]');
    assert.ok(mode, 'Expected the Stop body setting to be visible');
    assert.equal(mode.value, 'default');
    await editSetting(app, 'stop_body', 'stop_before');
    await editSetting(app, 'stop_before', 'END', 'input');
    const header = app.document.querySelector('[data-field="marker_header"]');
    assert.equal(header.required, true);
    assert.deepEqual([...header.options].slice(1).map((option) => [option.textContent, option.value]), [
      ['@region', 'region'], ['@sales', 'sales'],
    ]);
    await editSetting(app, 'marker_header', 'region');
    await app.click('#save');
    assert.equal(puts().length, 1);
    assert.deepEqual(JSON.parse(puts()[0].options.body).configuration.steps.raw, {
      ...expected, stop_before: 'END', marker_header: 'region',
    });

    const loads = () => app.calls.filter(({ url, options }) => url.startsWith('/api/report?') && options.method === 'GET');
    const previousLoads = loads().length;
    await app.click('[data-report="monthly_sales"]');
    assert.equal(loads().length, previousLoads + 1);
    assert.equal(app.document.querySelector('[data-field="stop_body"]').value, 'stop_before');
    assert.equal(app.document.querySelector('[data-field="stop_before"]').value, 'END');
    assert.equal(app.document.querySelector('[data-field="marker_header"]').value, 'region');

    await editSetting(app, 'stop_body', 'stop_at');
    assert.equal(app.document.querySelector('[data-field="stop_before"]'), null);
    assert.equal(app.document.querySelector('[data-field="stop_at"]').value, 'END');
    await app.click('#save');
    assert.equal(puts().length, 2);
    assert.deepEqual(JSON.parse(puts()[1].options.body).configuration.steps.raw, {
      ...expected, stop_at: 'END', marker_header: 'region',
    });

    await editSetting(app, 'stop_body', 'default');
    assert.equal(app.document.querySelector('[data-field="stop_at"]'), null);
    assert.equal(app.document.querySelector('[data-field="marker_header"]'), null);
    await app.click('#save');
    assert.equal(puts().length, 3);
    assert.deepEqual(JSON.parse(puts()[2].options.body).configuration.steps.raw, expected);
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('Excel body stop validation keeps JSON drafts and requires a current header and nonblank marker', async () => {
  const app = await openApp();
  try {
    const puts = () => app.calls.filter(({ options }) => options.method === 'PUT');
    const periodHeader = '{{ reporting_period.business_end:MMDDYYYY }}';
    await editSetting(app, 'stop_body', 'stop_before');
    await editSetting(app, 'stop_before', ` ${periodHeader} `, 'input');
    await editSetting(app, 'marker_header', 'region');
    await editSetting(app, 'columns', 'invalid json');
    await editSetting(app, 'stop_body', 'stop_at');
    assert.equal(app.document.querySelector('[data-field="columns"]').value, 'invalid json');
    assert.equal(app.document.querySelector('[data-field="columns"]').getAttribute('aria-invalid'), 'true');
    await app.click('#save');
    assert.match(app.byId('notice').textContent, /highlighted settings/);
    assert.equal(puts().length, 0);

    await editSetting(app, 'columns', JSON.stringify(['sales', periodHeader]));
    const header = app.document.querySelector('[data-field="marker_header"]');
    assert.equal(header.value, '');
    assert.deepEqual([...header.options].slice(1).map((option) => option.textContent), ['@sales', `@${periodHeader}`]);
    await app.click('#save');
    assert.match(app.byId('notice').textContent, /Search in selected column/i);
    assert.equal(puts().length, 0);

    await editSetting(app, 'marker_header', periodHeader);
    await app.click('#save');
    assert.equal(puts().length, 1);
    const saved = JSON.parse(puts()[0].options.body).configuration.steps.raw;
    assert.equal(saved.marker_header, periodHeader);
    assert.equal(saved.stop_at, ` ${periodHeader} `);

    await editSetting(app, 'stop_at', '   ', 'input');
    await app.click('#save');
    assert.match(app.byId('notice').textContent, /marker text/i);
    assert.equal(puts().length, 1);
    await editSetting(app, 'stop_body', 'default');
    await app.click('#save');
    assert.equal(puts().length, 2);
    const reset = JSON.parse(puts()[1].options.body).configuration.steps.raw;
    assert.deepEqual(reset, {
      type: 'excel_table', source: 'sales_pack', sheet: 'Sales', columns: ['sales', periodHeader], target_table: 'inputs.sales',
    });
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('Excel body stop editing preserves a header reference authored in report YAML', async () => {
  const app = await openApp();
  try {
    Object.assign(app.report.configuration.steps.raw, { stop_before: 'END', marker_header: 'REGION' });
    await app.click('[data-report="monthly_sales"]');
    const header = app.document.querySelector('[data-field="marker_header"]');
    assert.ok(header, 'Expected the authored reference to be shown');
    assert.equal(header.value, 'REGION');
    assert.match(header.selectedOptions[0].textContent, /@REGION.*YAML/);
    await editSetting(app, 'stop_body', 'stop_at');
    await app.click('#save');
    assert.equal(app.report.configuration.steps.raw.marker_header, 'REGION');
    assert.equal(app.report.configuration.steps.raw.stop_at, 'END');
    await editSetting(app, 'marker_header', 'region');
    await app.click('#save');
    assert.equal(app.report.configuration.steps.raw.marker_header, 'region');
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('Excel body stop editor accepts a templated column list and an authored header reference', async () => {
  const app = await openApp();
  try {
    Object.assign(app.report.configuration.steps.raw, {
      columns: "{{ ['region', 'sales'] }}", stop_before: 'END', marker_header: 'region',
    });
    await app.click('[data-report="monthly_sales"]');
    const header = app.document.querySelector('[data-field="marker_header"]');
    assert.ok(header, 'Expected an editable header reference for templated columns');
    assert.equal(header.tagName, 'INPUT');
    assert.equal(header.value, 'region');
    assert.equal(app.document.querySelector('[data-field="stop_body"]').value, 'stop_before');
    await editSetting(app, 'marker_header', 'sales', 'input');
    await app.click('#save');
    assert.equal(app.report.configuration.steps.raw.marker_header, 'sales');
    assert.equal(app.report.configuration.steps.raw.columns, "{{ ['region', 'sales'] }}");
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('Excel body stop controls remain available when table_name is null', async () => {
  const app = await openApp();
  try {
    Object.assign(app.report.configuration.steps.raw, {
      table_name: null, stop_before: 'END', marker_header: 'region',
    });
    await app.click('[data-report="monthly_sales"]');
    assert.ok(app.document.querySelector('[data-field="columns"]'));
    assert.equal(app.document.querySelector('[data-field="table_name"]'), null);
    assert.equal(app.document.querySelector('[data-field="stop_body"]').value, 'stop_before');
    await editSetting(app, 'stop_before', ' ', 'input');
    await app.click('#save');
    assert.match(app.byId('notice').textContent, /marker text/i);
    assert.equal(app.calls.filter(({ options }) => options.method === 'PUT').length, 0);
    await editSetting(app, 'stop_before', 'DONE', 'input');
    await app.click('#save');
    assert.equal(app.report.configuration.steps.raw.stop_before, 'DONE');
    assert.equal(app.report.configuration.steps.raw.table_name, null);
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('adding a node preserves the hand-arranged graph across saves until Arrange nodes', async () => {
  const app = await openApp();
  const positions = () => Object.fromEntries([...app.document.querySelectorAll('.node')].map(node =>
    [node.dataset.node, { x: parseFloat(node.style.left), y: parseFloat(node.style.top) }]));
  try {
    const original = positions();
    const node = app.document.querySelector('[data-node="raw"] .node-select');
    node.dispatchEvent(new app.window.MouseEvent('pointerdown', { bubbles: true, button: 0 }));
    app.window.dispatchEvent(new app.window.MouseEvent('pointerup', { clientX: 270, clientY: 450 }));
    await tick();
    const manual = positions();
    assert.equal(manual.raw.x, original.raw.x + 270);
    assert.ok(app.document.querySelector('.stage-strip.mixed'));
    assert.equal(app.document.querySelectorAll('.stage-divider').length, 0);
    await app.click('#add-step');
    await app.click('[data-add="dbt_table"]');
    await editInput(app, '#new-name', 'another');
    app.byId('name-form').dispatchEvent(new app.window.Event('submit', { bubbles: true, cancelable: true }));
    await waitFor(() => positions().another);
    const after = positions();
    for (const id of Object.keys(manual)) assert.deepEqual(after[id], manual[id]);
    await app.click('#save');
    await waitFor(() => app.report.layout.another);
    await app.click('[data-report="monthly_sales"]');
    assert.deepEqual(positions(), after);
    await app.click('[aria-label="Arrange nodes"]');
    assert.equal(positions().raw.x, original.raw.x);
    assert.equal(app.document.querySelector('.stage-strip.mixed'), null);
    assert.equal(app.document.querySelectorAll('.stage-divider').length, 3);
    await app.click('#save');
    await waitFor(() => Object.keys(app.report.layout).length === 0);
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('adding/removing nodes and dragging preserve layout; run progress and history update', async () => {
  const app = await openApp();
  try {
    await app.click('#add-step');
    await app.click('[data-add="dbt_table"]');
    const name = app.byId('new-name');
    name.value = 'extra_summary';
    name.dispatchEvent(new app.window.Event('input', { bubbles: true }));
    app.byId('name-form').dispatchEvent(new app.window.Event('submit', { bubbles: true, cancelable: true }));
    await tick();
    assert.equal(app.document.querySelectorAll('.node').length, 7);
    assert.ok(app.byId('model-sql'));
    await app.click('#delete-node');
    assert.equal(app.document.querySelectorAll('.node').length, 6);
    const node = app.document.querySelector('[data-node="raw"]');
    const oldLeft = parseFloat(node.style.left);
    node.querySelector('.node-select').dispatchEvent(new app.window.MouseEvent('pointerdown', { bubbles: true, clientX: 100, clientY: 100, button: 0 }));
    app.window.dispatchEvent(new app.window.MouseEvent('pointermove', { clientX: 140, clientY: 120 }));
    app.window.dispatchEvent(new app.window.MouseEvent('pointerup', { clientX: 140, clientY: 120 }));
    await tick();
    assert.equal(parseFloat(node.style.left), oldLeft + 40);
    await app.click('#run');
    await waitFor(() => app.calls.some((call) => call.url === '/api/runs' && call.options.method === 'POST'));
    assert.equal(app.report.layout.raw.x, oldLeft + 40);
    assert.match(app.byId('run-detail').textContent, /Starting report engine/);
    assert.equal(app.byId('save').disabled, true);
    app.runs[0].status = 'SUCCESS';
    app.runs[0].nodes = { raw: 'SUCCESS', summary: 'SUCCESS', report: 'SUCCESS' };
    app.runs[0].logs = [{ message: 'Report complete', time: 1795850000 }];
    await app.poll();
    assert.equal(app.byId('save').disabled, false);
    assert.match(app.byId('run-logs').textContent, /Report complete/);
    await app.click('#tab-runs');
    assert.equal(app.byId('runs-view').querySelectorAll('tbody tr').length, 1);
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('the canvas drawing grows for nodes while the workspace follows page height', async () => {
  const app = await openApp();
  try {
    const node = app.document.querySelector('[data-node="raw"]');
    node.querySelector('.node-select').dispatchEvent(new app.window.MouseEvent('pointerdown', { bubbles: true, clientX: 100, clientY: 100, button: 0 }));
    app.window.dispatchEvent(new app.window.MouseEvent('pointermove', { clientX: 100, clientY: 1100 }));
    app.window.dispatchEvent(new app.window.MouseEvent('pointerup', { clientX: 100, clientY: 1100 }));
    await tick();
    const canvas = app.document.querySelector('.canvas');
    const height = parseFloat(canvas.style.height);
    assert.ok(height >= parseFloat(node.style.top) + 300, 'Leave space for another node below the lowest node');
    assert.equal(Number(app.document.querySelector('.edges').getAttribute('height')), height);
    assert.equal(app.window.getComputedStyle(app.byId('workbench-panels')).height, 'auto');
    assert.notEqual(app.window.getComputedStyle(app.document.querySelector('.canvas-panel')).height, 'auto');
    assert.equal(parseFloat(app.window.getComputedStyle(app.document.querySelector('.canvas-scroll')).minHeight), 0);
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('dragging a node accounts for page scrolling during the drag', async () => {
  const app = await openApp();
  try {
    const node = app.document.querySelector('[data-node="raw"]');
    const top = parseFloat(node.style.top);
    node.querySelector('.node-select').dispatchEvent(new app.window.MouseEvent('pointerdown', { bubbles: true, clientX: 100, clientY: 100, button: 0 }));
    Object.defineProperty(app.window, 'scrollY', { value: 350, configurable: true });
    app.window.dispatchEvent(new app.window.MouseEvent('pointermove', { clientX: 100, clientY: 120 }));
    app.window.dispatchEvent(new app.window.MouseEvent('pointerup', { clientX: 100, clientY: 120 }));
    await tick();
    assert.equal(parseFloat(node.style.top), top + 370);
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('releasing a node after page scrolling applies its final position without another move', async () => {
  const app = await openApp();
  try {
    const node = app.document.querySelector('[data-node="raw"]');
    const top = parseFloat(node.style.top);
    node.querySelector('.node-select').dispatchEvent(new app.window.MouseEvent('pointerdown', { bubbles: true, clientX: 100, clientY: 100, button: 0 }));
    Object.defineProperty(app.window, 'scrollY', { value: 350, configurable: true });
    app.window.dispatchEvent(new app.window.MouseEvent('pointerup', { clientX: 100, clientY: 100 }));
    await tick();
    assert.equal(parseFloat(node.style.top), top + 350);
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('dragging a node accounts for scrolling inside the canvas during the drag', async () => {
  const app = await openApp();
  try {
    const node = app.document.querySelector('[data-node="raw"]');
    const canvasScroll = app.document.querySelector('.canvas-scroll');
    const left = parseFloat(node.style.left);
    const top = parseFloat(node.style.top);
    node.querySelector('.node-select').dispatchEvent(new app.window.MouseEvent('pointerdown', { bubbles: true, clientX: 100, clientY: 100, button: 0 }));
    canvasScroll.scrollLeft += 35;
    canvasScroll.scrollTop += 180;
    app.window.dispatchEvent(new app.window.MouseEvent('pointerup', { clientX: 100, clientY: 100 }));
    await tick();
    assert.equal(parseFloat(node.style.left), left + 35);
    assert.equal(parseFloat(node.style.top), top + 180);
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('grabbing blank space pans the view without changing selection or saved positions', async () => {
  const app = await openApp();
  try {
    const viewport = app.document.querySelector('.canvas-scroll');
    const plane = app.document.querySelector('.canvas-plane');
    const raw = runNode(app, 'raw');
    const start = [viewport.scrollLeft, viewport.scrollTop];
    const original = raw.style.cssText;
    const point = (target, event, x, y) => target.dispatchEvent(
      new app.window.MouseEvent(event, { bubbles: true, clientX: x, clientY: y, button: 0 }));
    await toggleRunNode(app, 'raw');
    point(plane.querySelector('.edges'), 'pointerdown', 150, 100);
    point(app.window, 'pointermove', 90, 145);
    await tick();
    assert.ok(plane.classList.contains('panning'));
    assert.equal(viewport.scrollLeft, start[0] + 60);
    assert.equal(viewport.scrollTop, start[1] - 45);
    point(app.window, 'pointerup', 70, 145);
    await tick();
    assert.equal(plane.classList.contains('panning'), false);
    for (const target of [raw.querySelector('.node-subtitle'), plane.querySelector('.edge-hit')]) {
      point(target, 'pointerdown', 140, 100);
      point(app.window, 'pointerup', 190, 70);
    }
    point(plane, 'pointerdown', 140, 100);
    app.window.dispatchEvent(new app.window.KeyboardEvent('keydown', { key: 'Escape' }));
    point(app.window, 'pointermove', 180, 95);
    assert.equal(viewport.scrollLeft, start[0] + 80);
    assert.equal(viewport.scrollTop, start[1] - 45);
    await app.click('.zoom-reset');
    assert.deepEqual([viewport.scrollLeft, viewport.scrollTop], start);
    assert.ok(raw.classList.contains('marked'));
    assert.equal(raw.style.cssText, original);
    assert.equal(app.byId('draft-state').classList.contains('unsaved'), false);
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('zoom keeps dividers aligned, scales node drags and leaves port hit testing in screen coordinates', async () => {
  const app = await openApp();
  try {
    const viewport = app.document.querySelector('.canvas-scroll');
    const controls = app.document.querySelector('.canvas-viewport > .zoom-controls');
    assert.equal(app.window.getComputedStyle(controls).position, 'absolute');
    assert.ok(controls.querySelector('[aria-label="Zoom in"] wb-icon[name="zoom-in"] svg'));
    assert.ok(controls.querySelector('[aria-label="Zoom out"] wb-icon[name="zoom-out"] svg'));
    assert.equal(viewport.contains(controls), false);
    const left = viewport.scrollLeft;
    const top = viewport.scrollTop;
    const raw = runNode(app, 'raw');
    const originalX = parseFloat(raw.style.left);
    const originalY = parseFloat(raw.style.top);
    const zoom = () => app.document.querySelector('.zoom-reset').textContent;
    const divider = app.document.querySelector('.stage-divider');
    const band = app.document.querySelector('[data-stage="Sources"]');
    const width = parseFloat(band.style.width);
    Object.defineProperty(viewport, 'clientWidth', { value: 600 });
    for (let i = 0; i < 6; i++) await app.click('[aria-label="Zoom out"]');
    assert.equal(zoom(), '40%');
    assert.ok(app.document.querySelector('[aria-label="Zoom out"]').disabled);
    const scaledWidth = parseFloat(app.document.querySelector('.canvas-plane').style.width);
    assert.equal(viewport.scrollLeft, left + (scaledWidth - viewport.clientWidth) / 2);
    await app.click('[aria-label="Zoom in"]');
    assert.equal(zoom(), '50%');
    assert.equal(parseFloat(band.style.width), width / 2);
    assert.equal(parseFloat(divider.style.left), left + width / 2);
    assert.equal(app.document.querySelector('.canvas').style.transform, 'scale(0.5)');
    assert.equal(app.byId('draft-state').classList.contains('unsaved'), false);
    raw.querySelector('.node-select').dispatchEvent(new app.window.MouseEvent('pointerdown', { bubbles: true }));
    viewport.scrollTop += 10;
    app.window.dispatchEvent(new app.window.MouseEvent('pointerup', { clientX: 30, clientY: 5 }));
    await tick();
    assert.equal(parseFloat(raw.style.left), originalX + 60);
    assert.equal(parseFloat(raw.style.top), originalY + 30);
    const before = app.document.querySelectorAll('.edge').length;
    app.document.elementFromPoint = (x, y) => x === 80 && y === 90 ? runNode(app, 'report').querySelector('.port-in') : null;
    raw.querySelector('.port-out').dispatchEvent(new app.window.MouseEvent('pointerdown', { bubbles: true }));
    app.window.dispatchEvent(new app.window.MouseEvent('pointerup', { clientX: 80, clientY: 90 }));
    await tick();
    assert.equal(app.document.querySelectorAll('.edge').length, before + 1);
    await app.click('.zoom-reset');
    assert.equal(zoom(), '100%');
    assert.equal(viewport.scrollLeft, left);
    assert.equal(viewport.scrollTop, top);
    assert.equal(parseFloat(raw.style.left), originalX + 60);
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('Add node menu remains usable when the canvas is short', async () => {
  const app = await openApp();
  try {
    Object.defineProperty(app.window, 'innerHeight', { value: 190, configurable: true });
    app.byId('add-step').getBoundingClientRect = () => ({ top: 50, bottom: 84, left: 200, right: 300 });
    await app.click('#add-step');
    const menu = app.document.querySelector('.add-menu .dropdown');
    assert.ok(menu);
    assert.equal(app.window.getComputedStyle(menu).position, 'fixed');
    assert.equal(app.window.getComputedStyle(menu).overflowY, 'auto');
    assert.equal(menu.style.maxHeight, '98px');
    assert.equal(menu.querySelectorAll('button').length, 9);
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('choosing header rows refreshes the open preview and saves the flattened names', async () => {
  const app = await openApp(undefined, undefined, undefined, {
    mailSources: { mail: { outlook: { subject: ['Sales'] } } },
  });
  try {
    await app.click('#add-step');
    await app.click('[data-add="email_table"]');
    await editInput(app, '#new-name', 'groups');
    app.byId('name-form').dispatchEvent(new app.window.Event('submit', { bubbles: true, cancelable: true }));
    await waitFor(() => app.document.querySelector('[data-preview-tables]'));
    await app.click('[data-preview-tables]');
    await waitFor(() => app.document.querySelector('[data-select-table]'));
    await app.click('[data-header-picker] summary');
    await app.click('[data-header-row="1"]');
    await app.click('[data-header-row="2"]');
    await waitFor(() => app.byId('inspector').textContent.includes('A_qty'));
    await app.click('[data-select-table]');
    await app.click('#save');
    await waitFor(() => app.report.configuration.steps.groups);
    const step = app.report.configuration.steps.groups;
    assert.deepEqual([...step.required_headers], ['A_qty','B_qty']);
    assert.equal(step.header_row, 1);
    assert.equal(step.header_row_end, 2);
    await editSetting(app, 'header_row', '3', 'input');
    await app.click('#save');
    assert.equal(app.report.configuration.steps.groups.header_row, 1);
    await app.click('[data-auto-headers]');
    await app.click('#save');
    await waitFor(() => app.report.configuration.steps.groups.header_row == null);
    assert.equal(app.report.configuration.steps.groups.header_row_end, undefined);
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('manual email headers support a one-based header row and switching mail sources', async () => {
  const app = await openApp(undefined, undefined, undefined, {
    mailSources: { first: { outlook: { subject: ['Sales'] } }, second: { outlook: { subject: ['Sales'] } } },
  });
  try {
    await app.click('#add-step');
    await app.click('[data-add="email_table"]');
    await editInput(app, '#new-name', 'monthly');
    app.byId('name-form').dispatchEvent(new app.window.Event('submit', { bubbles: true, cancelable: true }));
    await waitFor(() => app.document.querySelector('[data-node="monthly"]'));
    const preview = app.document.querySelector('[data-preview-tables]');
    assert.equal(preview.disabled, true);
    await editSetting(app, 'mail', 'first');
    await editSetting(app, 'header_row', '2', 'input');
    await app.click('[data-preview-tables]');
    await waitFor(() => app.document.querySelector('[data-select-table]'));
    const request = JSON.parse(app.calls.find(call => call.url === '/api/email-tables').options.body);
    assert.equal(request.header_row, 2);
    assert.equal(request.source, 'first');
    await editSetting(app, 'mail', 'second');
    assert.equal(app.document.querySelector('[data-select-table]'), null);
    await editSetting(app, 'required_headers', 'Region\nregion', 'input');
    await app.click('#save');
    assert.equal(app.report.configuration.steps.monthly, undefined);
    await editSetting(app, 'required_headers', 'Region\nSales {{ reporting_period.calendar_end:MMDD }}', 'input');
    await app.click('#save');
    await waitFor(() => app.report.configuration.steps.monthly);
    const saved = app.report.configuration.steps.monthly;
    assert.deepEqual([...saved.depends_on], ['source:second']);
    assert.equal(saved.header_row, 2);
    assert.equal(saved.required_headers[1], 'Sales {{ reporting_period.calendar_end:MMDD }}');
    assert.equal(saved.mappings, undefined);
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('dark theme is the default, toggles to light, and restores the saved preference', async () => {
  const app = await openApp();
  try {
    assert.equal(app.document.documentElement.dataset.theme, 'dark');
    assert.equal(app.window.getComputedStyle(app.document.documentElement).getPropertyValue('--background').trim(), '#111821');
    await app.click('#theme-toggle');
    assert.equal(app.document.documentElement.dataset.theme, 'light');
    assert.equal(app.window.getComputedStyle(app.document.documentElement).getPropertyValue('--background').trim(), '#f4f7fb');
    assert.equal(app.window.localStorage.getItem('workbench-theme'), 'light');
    assert.match(app.byId('theme-toggle').getAttribute('aria-label'), /dark/);
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
  const reopened = await openApp('light');
  try { assert.equal(reopened.document.documentElement.dataset.theme, 'light'); }
  finally { reopened.close(); }
});

test('a poll started before Run cannot replace the newly queued execution', async () => {
  const app = await openApp();
  try {
    app.delayNextRuns();
    const pendingPoll = app.poll();
    await waitFor(() => app.hasPendingRuns);
    await app.click('#run');
    await waitFor(() => app.byId('run-detail'));
    assert.equal(app.byId('save').disabled, true);
    app.releaseRuns();
    await pendingPoll;
    assert.equal(app.byId('save').disabled, true);
    assert.ok(app.byId('run-detail'));
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('canvas and activity dividers resize independently and restore the saved sizes', async () => {
  const app = await openApp();
  let preferences;
  try {
    const settings = app.document.querySelector('[aria-label="Resize asset settings"]');
    assert.ok(settings, 'The settings pane needs a draggable divider');
    settings.dispatchEvent(new app.window.MouseEvent('pointerdown', { bubbles: true, button: 0, clientX: 500 }));
    app.window.dispatchEvent(new app.window.MouseEvent('pointermove', { clientX: 420 }));
    app.window.dispatchEvent(new app.window.MouseEvent('pointerup', { clientX: 420 }));
    await tick();
    assert.equal(settings.getAttribute('aria-valuenow'), '390');
    assert.equal(app.byId('workbench-panels').style.getPropertyValue('--settings-width'), '390px');
    const canvas = app.document.querySelector('[aria-label="Resize workflow canvas"]');
    assert.ok(canvas, 'The canvas needs its own vertical resize handle');
    canvas.dispatchEvent(new app.window.MouseEvent('pointerdown', { bubbles: true, button: 0, clientY: 500 }));
    app.window.dispatchEvent(new app.window.MouseEvent('pointermove', { clientY: 1900 }));
    app.window.dispatchEvent(new app.window.MouseEvent('pointerup', { clientY: 1900 }));
    await tick();
    assert.equal(canvas.getAttribute('aria-valuenow'), '1920');
    assert.equal(app.byId('workbench-panels').style.getPropertyValue('--editor-height'), '1920px');
    assert.equal(app.window.getComputedStyle(app.byId('workbench-panels')).height, 'auto');
    assert.equal(app.byId('workbench-panels').style.getPropertyValue('--activity-height'), '260px');
    const activity = app.document.querySelector('[aria-label="Resize run activity"]');
    activity.dispatchEvent(new app.window.MouseEvent('pointerdown', { bubbles: true, button: 0, clientY: 2000 }));
    app.window.dispatchEvent(new app.window.MouseEvent('pointermove', { clientY: 2080 }));
    app.window.dispatchEvent(new app.window.MouseEvent('pointerup', { clientY: 2080 }));
    await tick();
    assert.equal(activity.getAttribute('aria-valuenow'), '340');
    assert.equal(app.byId('workbench-panels').style.getPropertyValue('--activity-height'), '340px');
    assert.equal(app.byId('workbench-panels').style.getPropertyValue('--editor-height'), '1920px');
    assert.match(app.window.getComputedStyle(app.byId('workbench-panels')).gridTemplateRows, /(?:340px|var\(--activity-height\))/);
    assert.match(app.window.getComputedStyle(app.byId('workbench-panels')).gridTemplateRows, /max-content/);
    assert.match(app.window.getComputedStyle(app.document.querySelector('.editor-row')).gridTemplateColumns, /(?:390px|var\(--settings-width\))/);
    assert.equal(app.window.getComputedStyle(app.document.querySelector('.settings-pane')).overflow, 'hidden');
    assert.equal(app.window.getComputedStyle(app.document.querySelector('.inspector-content')).overflow, 'auto');
    assert.equal(parseFloat(app.window.getComputedStyle(app.document.querySelector('.inspector-content')).minHeight), 0);
    assert.equal(app.byId('draft-state').textContent, 'All changes saved');
    preferences = JSON.parse(app.window.localStorage.getItem('workbench-panels'));
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
  const reopened = await openApp(undefined, preferences);
  try {
    assert.equal(reopened.document.querySelector('[aria-label="Resize asset settings"]').getAttribute('aria-valuenow'), '390');
    assert.equal(reopened.document.querySelector('[aria-label="Resize workflow canvas"]').getAttribute('aria-valuenow'), '1920');
    assert.equal(reopened.document.querySelector('[aria-label="Resize run activity"]').getAttribute('aria-valuenow'), '340');
  } finally { reopened.close(); }
});

test('canvas resizing continues when the page scrolls during a drag', async () => {
  const app = await openApp();
  try {
    const canvas = app.document.querySelector('[aria-label="Resize workflow canvas"]');
    canvas.dispatchEvent(new app.window.MouseEvent('pointerdown', { bubbles: true, button: 0, clientY: 500 }));
    Object.defineProperty(app.window, 'scrollY', { value: 900, configurable: true });
    app.window.dispatchEvent(new app.window.MouseEvent('pointermove', { clientY: 500 }));
    app.window.dispatchEvent(new app.window.MouseEvent('pointerup', { clientY: 500 }));
    await tick();
    assert.equal(canvas.getAttribute('aria-valuenow'), '1420');
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('Configuration grows with a canvas taller than the viewport', async () => {
  const app = await openApp(undefined, { settingsWidth: 310, activityHeight: 260, canvasHeight: 2400 });
  try {
    const panels = app.byId('workbench-panels');
    const row = app.document.querySelector('.editor-row');
    const settings = app.document.querySelector('.settings-pane');
    const inspector = app.byId('inspector');
    assert.equal(panels.style.getPropertyValue('--editor-height'), '2400px');
    assert.equal(app.window.getComputedStyle(row).overflow, 'visible');
    assert.match(app.window.getComputedStyle(row).height, /^(?:2400px|var\(--editor-height\))$/);
    assert.equal(app.window.getComputedStyle(settings).position, 'sticky');
    assert.match(app.window.getComputedStyle(settings).height, /^(?:2400px|var\(--editor-height\))$/);
    assert.equal(app.window.getComputedStyle(settings).maxHeight, 'none');
    assert.equal(app.window.getComputedStyle(inspector).height, '100%');
    assert.equal(app.window.getComputedStyle(inspector).maxHeight, 'none');
    assert.equal(app.window.getComputedStyle(app.document.querySelector('.inspector-content')).overflow, 'auto');
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('workflow panels reflow when their container resizes without a window resize', async () => {
  const viewport = { width: 1000, height: 700 };
  const app = await openApp(undefined, undefined, viewport, { observePanelSize: true });
  try {
    const panels = app.byId('workbench-panels');
    assert.equal(panels.classList.contains('stacked'), false);
    viewport.width = 500;
    app.resizePanels();
    await tick();
    assert.equal(panels.classList.contains('stacked'), true);
    assert.equal(app.document.querySelector('[aria-label="Resize asset settings"]'), null);
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('Configuration remains reachable in the page flow on narrow stacked layouts', async () => {
  const app = await openApp(undefined, { canvasHeight: 2400 }, { width: 500, height: 700 });
  try {
    const panels = app.byId('workbench-panels');
    const row = app.document.querySelector('.editor-row');
    const settings = app.document.querySelector('.settings-pane');
    assert.equal(panels.classList.contains('stacked'), true);
    assert.equal(row.classList.contains('stacked-settings'), true);
    assert.equal(app.window.getComputedStyle(row).height, 'auto');
    assert.match(app.window.getComputedStyle(row).gridTemplateRows, /(?:auto|max-content)\s*$/);
    assert.equal(app.window.getComputedStyle(settings).position, 'static');
    assert.equal(app.window.getComputedStyle(settings).height, 'auto');
    assert.equal(app.window.getComputedStyle(settings).maxHeight, 'none');
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('reopening Run Activity follows the last line of the same run', async () => {
  const app = await openApp(undefined, undefined, undefined, { logScrollHeight: 240 });
  try {
    await app.click('#run');
    app.runs[0].logs = [{ time: 1, message: 'Sample log line' }];
    await app.poll();
    assert.equal(app.byId('run-logs').scrollTop, 240);
    await app.click('#toggle-activity');
    assert.equal(app.byId('run-logs'), null);
    await app.click('#toggle-activity');
    assert.equal(app.byId('run-logs').scrollTop, 240);
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('E2 surfaces the failure in activity, canvas and settings and preserves unrelated failures', async () => {
  const app = await openApp();
  try {
    await app.click('#run');
    const run = app.runs[0];
    Object.assign(run, {
      status: 'FAILURE', source_revision: run.revision,
      nodes: { products: 'FAILURE', summary: 'SKIPPED', report: 'SKIPPED' },
      issues: [{ asset_id: 'products', code: 'excel.anchor_ambiguous', severity: 'error',
        title: 'Multiple matching labels', message: 'Found 2 matches on Summary (A1, C1).',
        suggestion: 'Narrow Search within.' }],
      console: 'Private traceback',
    });
    await app.poll();
    await app.poll();
    const panel = app.byId('run-detail');
    const card = panel.querySelector('.issue-card');
    assert.equal(panel.querySelectorAll('.issue-card').length, 1);
    assert.match(card.textContent, /products.*Multiple matching labels.*A1, C1.*Narrow Search within/s);
    assert.match(panel.textContent, /2 skipped steps/);
    assert.doesNotMatch(panel.textContent, /Private traceback/);
    assert.match(app.document.querySelector('[data-node="products"] .node-subtitle').textContent, /Multiple matching labels/);
    await app.click('#run-detail .open-node');
    assert.equal(app.document.activeElement, app.byId('inspector'));
    assert.match(app.byId('inspector').textContent, /Narrow Search within/);
    await app.click('#run-detail .view-diagnostics');
    assert.equal(app.byId('tab-diagnostics').getAttribute('aria-selected'), 'true');
    assert.equal(app.document.activeElement, app.byId('diagnostics-panel'));
    assert.match(app.byId('diagnostics-panel').textContent, /Private traceback/);
    assert.match(app.byId('diagnostics-panel').textContent, /excel.anchor_ambiguous/);
    await app.click('#toggle-activity');
    assert.equal(app.byId('run-detail'), null);
    await app.click('.view-run-errors');
    assert.equal(app.document.activeElement, app.byId('run-activity-panel'));
    assert.equal(app.byId('tab-run-activity').getAttribute('aria-selected'), 'true');
    app.runs.unshift({ ...run, id: 'unrelated', nodes: { raw: 'SUCCESS' }, issues: [],
      asset_nodes: { raw: 'SUCCESS', products: 'FAILURE' }, status: 'SUCCESS' });
    await app.poll();
    assert.match(app.byId('inspector').textContent, /Narrow Search within/);
    app.runs[0].nodes.products = 'SUCCESS';
    app.runs[0].asset_nodes.products = 'SUCCESS';
    await app.poll();
    assert.doesNotMatch(app.byId('inspector').textContent, /Narrow Search within/);
    assert.doesNotMatch(app.document.querySelector('[data-node="products"]').textContent, /Multiple matching labels/);
    assert.equal(app.byId('run-detail').querySelector('.open-node'), null);
    assert.match(app.byId('run-detail').textContent, /Narrow Search within/);
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('E2 keeps older runs and stale revisions separate from current settings', async () => {
  const app = await openApp('light');
  try {
    await app.click('#run');
    const run = app.runs[0];
    Object.assign(run, { status: 'FAILURE', source_revision: 'old',
      nodes: { 'source:sales_pack': 'FAILURE', raw: 'SKIPPED' }, console: 'Traceback: private path' });
    await app.poll();
    const panel = app.byId('run-detail');
    assert.match(panel.querySelector('.issue-card').textContent, /source:sales_pack/);
    assert.equal(panel.querySelector('.open-node'), null);
    assert.doesNotMatch(panel.textContent, /private path/);
    run.issues = [{ asset_id: 'source:sales_pack', severity: 'error', title: 'Previous version',
      code: 'file.missing', message: 'A required file is missing.', suggestion: 'Check the path.' }];
    await app.poll();
    assert.match(panel.textContent, /Previous version/);
    assert.equal(panel.querySelector('.open-node'), null);
    assert.doesNotMatch(app.document.querySelector('[data-node="source:sales_pack"]').textContent, /Previous version/);
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('E2 shows structured request issues once and clears them after a successful action', async () => {
  const app = await openApp();
  try {
    const fetch = app.window.fetch;
    app.window.fetch = async (url, options) => url === '/api/runs' && options.method === 'POST'
      ? { ok: false, status: 422, json: async () => ({
          error: 'Legacy summary', code: 'request.validation',
          issues: ['month', 'report_id'].map(field => ({ code: 'request.validation', severity: 'error',
            title: 'Invalid request field', message: 'Check ' + field, suggestion: 'Correct this value.' })),
        }) }
      : fetch(url, options);
    await app.click('#run');
    const notice = app.byId('notice');
    assert.equal(notice.querySelectorAll('.issue-card').length, 2);
    assert.match(notice.textContent, /Check month.*Check report_id/s);
    assert.doesNotMatch(notice.textContent, /Legacy summary/);
    app.window.fetch = fetch;
    await app.click('#run');
    assert.equal(app.byId('notice'), null);
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('E2 separates engine warnings from failed runs and keeps results through polling outages', async () => {
  const app = await openApp();
  try {
    await app.click('#run');
    Object.assign(app.runs[0], { status: 'SUCCESS', engine_warning: 'Technical engine details',
      asset_nodes: { summary: 'FAILURE' }, nodes: { raw: 'SUCCESS' },
      issues: [{ code: 'file.warning', severity: 'warning', title: 'Review the file', message: 'Check the input.' }] });
    await app.poll();
    const panel = app.byId('run-detail');
    assert.match(panel.querySelector('[data-severity="warning"]').textContent, /Review the file/);
    assert.doesNotMatch(panel.textContent, /Technical engine details|Step failed/);
    assert.equal(app.document.querySelector('.issue-count'), null);
    const fetch = app.window.fetch;
    app.window.fetch = async (...args) => {
      if (args[0] === '/api/runs') throw new Error('Disconnected');
      return fetch(...args);
    };
    await app.poll();
    assert.match(app.document.querySelector('.connection-warning').textContent, /last known results/);
    assert.match(panel.textContent, /Review the file/);
    app.window.fetch = fetch;
    await app.poll();
    assert.equal(app.document.querySelector('.connection-warning'), null);
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

async function failImport(app, field_path, asset_id = 'raw') {
  const run = app.runs[0];
  Object.assign(run, {
    status: 'FAILURE', source_revision: run.revision, nodes: { [asset_id]: 'FAILURE' },
    issues: [{ severity: 'error', asset_id, field_path, code: 'excel.read_failed',
      title: 'Check import', message: 'Review the extraction settings.' }],
  });
  await app.poll();
}

test('E3 opens the failed node at the field, expands its section and leaves the draft clean', async () => {
  const app = await openApp();
  try {
    await app.click('#run');
    await failImport(app, 'occurrence', 'products');
    await app.click('#run-detail .open-node');
    const inspector = app.byId('inspector');
    const input = inspector.querySelector('[data-field="occurrence"]');
    assert.equal(input.closest('details').open, true);
    assert.equal(app.document.activeElement, input);
    assert.match(app.byId(input.getAttribute('aria-describedby')).textContent, /Check import/);
    assert.equal(input.getAttribute('aria-invalid'), 'false');
    assert.match(app.byId('draft-state').textContent, /All changes saved/);
    input.closest('details').open = false;
    await app.click('#inspector .go-to-field');
    assert.equal(input.closest('details').open, true);
    assert.equal(app.document.activeElement, input);
    await editInput(app, '[data-field="occurrence"]', '0');
    assert.equal(input.getAttribute('aria-invalid'), 'true');
    assert.equal(input.hasAttribute('aria-describedby'), false);
    assert.equal(inspector.querySelector('.go-to-field'), null);
    assert.equal(app.byId('run-detail').querySelector('.open-node'), null);
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('E3 targets only the specified individual value and respects its match mode', async () => {
  const app = await openApp('light', undefined, undefined, { extraction: {
    individual_values: [{ anchor: 'Total', occurrence: 2 }, { anchor: 'Tax' }],
  } });
  try {
    await app.click('#run');
    for (const [path, selector] of [
      ['1.occurrence', '[data-value-row="1"] [data-field="match_mode"]'],
      ['1.within', '[data-value-row="1"] [data-field="within"]'],
      ['1.anchor', '[data-value-row="1"] [data-field="anchor"]'],
      ['1', '[data-value-row="1"]'],
      ['0.occurrence', '[data-value-row="0"] [data-field="occurrence"]'],
    ]) {
      await failImport(app, 'individual_values.' + path);
      await app.click('#run-detail .open-node');
      const target = app.document.querySelector(selector);
      assert.equal(app.document.activeElement, target, path);
      if (target.closest('details')) assert.equal(target.closest('details').open, true);
      if (path.startsWith('1')) assert.equal(app.document.querySelector('[data-value-row="0"] details').open, false);
    }
    assert.match(app.byId('draft-state').textContent, /All changes saved/);
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('E3 handles worksheet, headers, named tables and exact layouts without stealing focus on refresh', async () => {
  for (const [extraction, path, selector] of [
    [undefined, 'sheet', '[data-field="sheet"]'],
    [undefined, 'columns', '[data-field="columns"]'],
    [{ table_name: 'Totals' }, 'table_name', '[data-field="table_name"]'],
    [{ column_pattern: [{ type: 'header', name: 'Total' }] }, 'column_pattern', '.column-pattern'],
  ]) {
    const app = await openApp(undefined, undefined, undefined, { extraction });
    try {
      await app.click('#run');
      await failImport(app, path);
      const group = app.document.querySelector('[data-group="extraction"]');
      group.open = false;
      await app.click('#run-detail .open-node');
      assert.equal(app.document.activeElement, app.document.querySelector(selector), path);
      assert.equal(group.open, path !== 'sheet');
      app.byId('month').focus();
      await app.poll();
      assert.equal(app.document.activeElement, app.byId('month'));
      app.runs[0].nodes.raw = 'SUCCESS';
      app.runs[0].issues = [];
      await app.poll();
      assert.equal(app.document.querySelector(selector).hasAttribute('aria-describedby'), false);
      assert.deepEqual(app.errors, []);
    } finally { app.close(); }
  }
});

test('E3 falls back to the node for unavailable, unknown and malformed paths', async () => {
  const app = await openApp();
  try {
    await app.click('#run');
    for (const path of ['table_name', 'individual_values.9.anchor', 'sheet"], #run, [id="month', null]) {
      await failImport(app, path);
      await app.click('#run-detail .open-node');
      assert.equal(app.document.activeElement, app.byId('inspector'));
      assert.equal(app.document.querySelector('#inspector .go-to-field'), null);
    }
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('E3 links request errors only to available report controls', async () => {
  const app = await openApp(undefined, undefined, undefined, { variants: ['North', 'South'] });
  try {
    await editInput(app, '#run-variant', 'North', 'change');
    const fetch = app.window.fetch;
    app.window.fetch = async (url, options) => url === '/api/runs' && options.method === 'POST'
      ? { ok: false, status: 422, json: async () => ({
          error: 'Invalid fields',
          issues: ['month', 'variant', 'report_id', 'run'].map(field_path => ({
            field_path, code: 'request.validation', severity: 'error',
            title: 'Invalid request field', message: 'Check ' + field_path,
          })),
        }) }
      : fetch(url, options);
    await app.click('#run');
    const links = app.byId('notice').querySelectorAll('.go-to-field');
    assert.equal(links.length, 2);
    for (const [index, id] of ['month', 'run-variant'].entries()) {
      links[index].click();
      assert.equal(app.document.activeElement, app.byId(id));
    }
    assert.equal(app.byId('run-variant').value, 'North');
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('E4 opens API, SQL, email, template and Excel conversion settings for the affected asset', async () => {
  const app = await openApp(undefined, undefined, undefined, {
    mailSources: {
      feed: { api: { url: 'https://example.test/orders' } },
      closing: { outlook: { folder: 'Inbox', subject: ['Closing'] } },
      totals: { attachment: { mail: 'closing', filename: 'totals.xlsx', output_filename: 'totals.xlsx' } },
    },
    steps: {
      orders: { type: 'json_table', depends_on: ['source:feed'], target_table: 'inputs.orders' },
      prices: { type: 'email_table', depends_on: [], required_headers: ['Item', 'Price'], target_table: 'inputs.prices' },
    },
  });
  try {
    await app.click('#run');
    for (const [asset, path, selector] of [
      ['source:sales_pack', 'path', '[data-field="path"]'],
      ['source:closing', 'outlook.folder', '[data-field="folder"]'],
      ['source:totals', 'attachment.filename', '[data-field="filename"]'],
      ['source:totals', 'attachment.fallback_path', '[data-field="fallback_path"]'],
      ['source:feed', 'url', '[data-field="url"]'],
      ['source:feed', 'params', '[data-field="params"]'],
      ['orders', 'records_path', '[data-field="records_path"]'],
      ['orders', 'fields', '[data-field="fields"]'],
      ['raw', 'column_types', '[data-field="column_types"]'],
      ['summary', 'sql', '#model-sql'],
      ['summary', 'expected_output', '[data-field="expected_output"]'],
      ['prices', 'occurrence', '[data-field="occurrence"]'],
      ['prices', 'mappings.1.data_type', '[data-field="type-1"]'],
      ['report', 'template_path', '[data-field="template_path"]'],
    ]) {
      await failImport(app, path, asset);
      await app.click('#run-detail .open-node');
      const target = app.byId('inspector').querySelector(selector);
      assert.ok(target && app.document.activeElement === target, path);
      if (target.closest('details')) assert.equal(target.closest('details').open, true);
    }
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('bottom tabs separate run activity from diagnostics and support keyboard navigation', async () => {
  const files = [{ name: 'monthly_sales.xlsx', stage: 'reports', path: '/report.xlsx', url: '/api/output-files/report' }];
  const app = await openApp(undefined, undefined, undefined, {
    outputFiles: files, historyFiles: files,
  });
  try {
    const tablist = app.document.querySelector('[role="tablist"][aria-label="Run details"]');
    assert.ok(tablist);
    assert.equal(app.byId('tab-run-activity').getAttribute('aria-selected'), 'true');
    await app.click('#tab-diagnostics');
    assert.equal(app.byId('tab-diagnostics').getAttribute('aria-selected'), 'true');
    assert.match(app.byId('diagnostics-panel').textContent, /no diagnostics/i);
    app.byId('tab-diagnostics').dispatchEvent(new app.window.KeyboardEvent('keydown', { key: 'ArrowLeft', bubbles: true }));
    await tick();
    assert.equal(app.byId('tab-run-activity').getAttribute('aria-selected'), 'true');

    await app.click('#run');
    app.runs[0].status = 'SUCCESS';
    app.runs[0].logs = [{ message: 'Structured progress', time: 1795850000 }];
    app.runs[0].oversized_json_cells = { orders: 2 };
    app.runs[0].console = 'Raw process output';
    await app.poll();
    assert.match(app.byId('run-activity-panel').textContent, /orders.*2 JSON cells.*DuckDB/);
    assert.match(app.byId('run-logs').textContent, /Structured progress/);
    assert.doesNotMatch(app.byId('run-logs').textContent, /Raw process output/);
    assert.ok(app.byId('run-detail').querySelector('a[href="/api/output-files/report"]'));
    await app.click('#tab-diagnostics');
    assert.match(app.byId('diagnostics-panel').textContent, /Raw process output/);
    assert.doesNotMatch(app.byId('diagnostics-panel').textContent, /Structured progress/);
    await app.click('#tab-run-activity');
    assert.ok(app.byId('run-detail').querySelector('a[href="/api/output-files/report"]'));
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('panel dividers support keyboard bounds and reset; narrow screens stack the settings', async () => {
  const app = await openApp();
  try {
    const settings = app.document.querySelector('[aria-label="Resize asset settings"]');
    assert.ok(settings);
    settings.dispatchEvent(new app.window.KeyboardEvent('keydown', { key: 'ArrowLeft', bubbles: true }));
    await tick();
    assert.equal(settings.getAttribute('aria-valuenow'), '326');
    settings.dispatchEvent(new app.window.KeyboardEvent('keydown', { key: 'End', bubbles: true }));
    await tick();
    assert.equal(settings.getAttribute('aria-valuenow'), settings.getAttribute('aria-valuemax'));
    settings.dispatchEvent(new app.window.MouseEvent('dblclick', { bubbles: true }));
    await tick();
    assert.equal(settings.getAttribute('aria-valuenow'), '310');
    const activity = app.document.querySelector('[aria-label="Resize run activity"]');
    activity.dispatchEvent(new app.window.KeyboardEvent('keydown', { key: 'Home', bubbles: true }));
    await tick();
    assert.equal(activity.getAttribute('aria-valuenow'), '160');
    activity.dispatchEvent(new app.window.MouseEvent('dblclick', { bubbles: true }));
    await tick();
    assert.equal(activity.getAttribute('aria-valuenow'), '260');
    const canvas = app.document.querySelector('[aria-label="Resize workflow canvas"]');
    canvas.dispatchEvent(new app.window.KeyboardEvent('keydown', { key: 'Home', bubbles: true }));
    await tick();
    assert.equal(canvas.getAttribute('aria-valuenow'), '180');
    canvas.dispatchEvent(new app.window.KeyboardEvent('keydown', { key: 'End', bubbles: true }));
    await tick();
    assert.equal(canvas.getAttribute('aria-valuenow'), '1180');
    canvas.dispatchEvent(new app.window.MouseEvent('dblclick', { bubbles: true }));
    await tick();
    assert.equal(canvas.getAttribute('aria-valuenow'), '520');
    await app.click('#toggle-activity');
    assert.equal(app.document.querySelector('[aria-label="Resize run activity"]'), null);
    assert.ok(app.document.querySelector('[aria-label="Resize workflow canvas"]'));
    assert.match(app.window.getComputedStyle(app.byId('workbench-panels')).gridTemplateRows, /max-content/);
    await app.click('#toggle-activity');
    assert.equal(app.document.querySelector('[aria-label="Resize run activity"]').getAttribute('aria-valuenow'), '260');
    await app.click('#tab-runs');
    assert.equal(app.document.querySelector('[aria-label="Resize asset settings"]'), null);
    assert.ok(app.document.querySelector('[aria-label="Resize upper panel"]'));
    assert.ok(app.document.querySelector('[aria-label="Resize run activity"]'));
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
  const narrow = await openApp(undefined, undefined, { width: 500, height: 700 });
  try {
    assert.equal(narrow.document.querySelector('[aria-label="Resize asset settings"]'), null);
    assert.ok(narrow.byId('inspector'));
    assert.ok(narrow.document.querySelector('.canvas-panel'));
    assert.match(narrow.window.getComputedStyle(narrow.document.querySelector('.editor-row')).gridTemplateRows, /(?:520px|var\(--editor-height\))/);
    assert.deepEqual(narrow.errors, []);
  } finally { narrow.close(); }
});

test('the UI identifies the served application build for support', async () => {
  const app = await openApp(undefined, undefined, undefined, { buildId: '0.1.0-20261129.7' });
  try {
    assert.match(app.byId('build-id').textContent, /0\.1\.0-20261129\.7/);
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('shared reports show their save destination and keep equal local IDs distinct', async () => {
  const app = await openApp(undefined, undefined, undefined, { shared: true });
  try {
    assert.match(app.byId('report-location').textContent, /Shared/);
    assert.match(app.byId('save').textContent, /Save shared report/);
    assert.equal(app.document.querySelectorAll('[data-report="monthly_sales"]').length, 2);
    await app.click('#save');
    const saved = app.calls.find((call) => call.options.method === 'PUT');
    assert.match(saved.url, /location=shared/);
    assert.equal(JSON.parse(saved.options.body).revision, 'shared-1');
    await app.click('[data-report="monthly_sales"][data-location="local"]');
    assert.match(app.byId('report-location').textContent, /Local/);
    assert.match(app.byId('save').textContent, /Save local report/);
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('running an unchanged shared report does not require a shared save', async () => {
  const app = await openApp(undefined, undefined, undefined, { shared: true, conflictOnSave: true });
  try {
    await app.click('#run');
    await waitFor(() => app.byId('run-detail'));
    assert.equal(app.calls.filter((call) => call.options.method === 'PUT').length, 0);
    const launch = app.calls.find((call) => call.url === '/api/runs' && call.options.method === 'POST');
    assert.equal(JSON.parse(launch.options.body).revision, 'shared-1');
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('execution limits validate both fields, preserve canceled values and save independently of reports', async () => {
  const app = await openApp();
  const edit = async (id, value) => {
    const input = app.byId(id);
    input.value = value;
    input.dispatchEvent(new app.window.Event('input', { bubbles: true }));
    await tick();
  };
  try {
    const runs = 'max-concurrent-runs', outlook = 'max-concurrent-outlook';
    await app.click('#execution-settings');
    assert.match(app.byId('execution-settings-dialog').textContent, /Variants of one report can run together/);
    assert.match(app.byId('execution-settings-dialog').textContent, /Cached mail and manual MSG files/);
    assert.equal(app.byId(runs).value, '3');
    assert.equal(app.byId(outlook).value, '1');
    for (const invalid of ['0', '1.5', '9', '']) {
      await edit(runs, invalid);
      assert.ok(app.byId('save-execution-settings').disabled);
    }
    await edit(runs, '8');
    await edit(outlook, '0');
    assert.ok(app.byId('save-execution-settings').disabled);
    await app.click('#execution-settings-form .secondary');
    assert.ok(!app.calls.some(call => call.url === '/api/settings/execution'));
    await app.click('#execution-settings');
    assert.equal(app.byId(runs).value, '3');
    await edit(runs, '8');
    await edit(outlook, '2');
    await app.click('#save-execution-settings');
    await waitFor(() => !app.byId('execution-settings-dialog'));
    const saved = app.calls.find(call => call.url === '/api/settings/execution');
    assert.equal(saved.options.method, 'PUT');
    assert.deepEqual(JSON.parse(saved.options.body), { max_concurrent_runs: 8, max_concurrent_outlook: 2 });
    assert.ok(!app.calls.some(call => call.options.method === 'PUT' && call.url !== '/api/settings/execution'));
    await app.click('#execution-settings');
    assert.equal(app.byId(runs).value, '8');
    assert.equal(app.byId(outlook).value, '2');
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('folder settings can select a shared default without moving the sandbox', async () => {
  const app = await openApp();
  try {
    assert.ok(app.byId('report-folders'));
    await app.click('#report-folders');
    const input = app.byId('shared-reports-path');
    input.value = '/team/reports';
    input.dispatchEvent(new app.window.Event('input', { bubbles: true }));
    await tick();
    app.byId('report-folders-form').dispatchEvent(new app.window.Event('submit', { bubbles: true, cancelable: true }));
    await waitFor(() => !app.byId('report-folders-dialog'));
    const request = app.calls.find((call) => call.url === '/api/settings');
    assert.equal(JSON.parse(request.options.body).shared_reports_path, '/team/reports');
    assert.equal(JSON.parse(request.options.body).default_location, 'shared');
    assert.match(app.byId('report-location').textContent, /Shared/);
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('output folder settings preview customization and save it with report preferences', async () => {
  const app = await openApp();
  try {
    assert.equal(app.document.querySelector('[aria-label="Report period"]').value, '2026-10');
    await app.click('#report-folders');
    await waitFor(() => app.byId('output-path-preview')?.textContent.includes('/sandbox/output/monthly_sales/2026-10/reports/monthly_sales.xlsx'));
    const root = app.byId('output-root');
    const layout = app.byId('output-template');
    assert.equal(root.value, '');
    assert.equal(layout.value, '{report}/{period}/{stage}');
    root.value = '/custom';
    root.dispatchEvent(new app.window.Event('input', { bubbles: true }));
    layout.value = '{period}/{report}/{stage}';
    layout.dispatchEvent(new app.window.Event('input', { bubbles: true }));
    await waitFor(() => app.byId('output-path-preview')?.textContent.includes('/custom/2026-10/monthly_sales/reports/monthly_sales.xlsx'));
    app.byId('report-folders-form').dispatchEvent(new app.window.Event('submit', { bubbles: true, cancelable: true }));
    await waitFor(() => !app.byId('report-folders-dialog'));
    const saved = JSON.parse(app.calls.find(call => call.url === '/api/settings').options.body);
    assert.equal(saved.output_root, '/custom');
    assert.equal(saved.output_template, '{period}/{report}/{stage}');
    assert.equal(saved.default_location, 'local');
    assert.ok(app.document.querySelector('.page-footer').textContent.includes('/custom'));
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('report output settings preview and save only the selected report override', async () => {
  const app = await openApp();
  try {
    await app.click('#report-output-settings');
    const input = app.byId('report-output-root');
    assert.ok(input);
    input.value = '/sales-exports';
    input.dispatchEvent(new app.window.Event('input', { bubbles: true }));
    await waitFor(() => app.byId('report-output-preview')?.textContent.includes('/sales-exports/monthly_sales/2026-10/inputs'));
    assert.deepEqual([...app.byId('report-output-preview').querySelectorAll('dt')].map(el => el.textContent),
      ['Sources', 'Extraction', 'Processing', 'Reports']);
    await app.click('#apply-report-output-settings');
    assert.match(app.byId('draft-state').textContent, /Unsaved/);
    await app.click('#save');
    await waitFor(() => app.calls.some(call => call.options.method === 'PUT' && call.url.startsWith('/api/report?')));
    const call = app.calls.find(call => call.options.method === 'PUT' && call.url.startsWith('/api/report?'));
    assert.deepEqual(JSON.parse(call.options.body).configuration.output_storage, { root: '/sales-exports' });
    assert.ok(!app.calls.some(call => call.url === '/api/settings'));
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('Report settings support inherited publication choices and optional workbook overrides', async () => {
  const app = await openApp();
  try {
    await app.click('#report-output-settings');
    const choice = (id, value) => {
      const select = app.byId(id);
      select.value = value;
      select.dispatchEvent(new app.window.Event('change', { bubbles: true }));
    };
    assert.equal(app.byId('report-mode').value, 'partial');
    assert.equal(app.byId('report-delivery').value, 'complete_only');
    choice('report-mode', 'strict');
    choice('report-missing-output', 'blank');
    await waitFor(() => !app.byId('apply-report-output-settings').disabled);
    await app.click('#apply-report-output-settings');
    await app.click('[aria-label="Configure report"]');
    assert.match(app.document.querySelector('[data-field="publication_mode"]').selectedOptions[0].textContent, /Strict/);
    assert.match(app.document.querySelector('[data-field="missing_output"]').selectedOptions[0].textContent, /blank/);
    await editSetting(app, 'publication_mode', 'partial');
    await editSetting(app, 'delivery_policy', 'include_partial');
    await editSetting(app, 'missing_output', 'error');
    await editSetting(app, 'missing_output', '');
    await app.click('#save');
    const config = app.report.configuration;
    assert.equal(config.publication.mode, 'strict');
    assert.equal(config.publication.missing_output, 'blank');
    assert.equal(config.steps.report.publication_mode, 'partial');
    assert.equal(config.steps.report.delivery_policy, 'include_partial');
    assert.ok(!('missing_output' in config.steps.report));
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('Run Activity explains partial publication even when the upstream run failed', async () => {
  const app = await openApp();
  try {
    await app.click('#run');
    await waitFor(() => app.runs.length === 1);
    Object.assign(app.runs[0], {status:'FAILURE', publications:{report:{partial:true,
      filename:'sales.partial.xlsx', inputs:{raw:{status:'reused',table:'inputs.raw'},
        summary:{status:'stale',table:'processed.summary',reason:'Input raw changed'}},
      diagnostics:['W1301 Sales!C6: Missing field'],diagnostic_count:1}}});
    await app.poll();
    await waitFor(() => app.byId('run-detail')?.textContent.includes('Partial workbook'));
    const detail = app.byId('run-detail').textContent;
    assert.match(detail, /processed.summary/);
    assert.match(detail, /Input raw changed/);
    assert.match(detail, /reused/);
    assert.match(detail, /W1301 Sales!C6/);
  } finally { app.close(); }
});

test('Excel report delivery previews the copy and retries a failed delivery from Run Activity', async () => {
  const app = await openApp();
  try {
    await app.click('[aria-label="Configure report"]');
    const field = app.document.querySelector('[data-field="delivery_folder"]');
    assert.ok(field);
    field.value = '/finance/{period}';
    field.dispatchEvent(new app.window.Event('input', { bubbles: true }));
    await waitFor(() => app.document.querySelector('[data-delivery-preview]')?.textContent.includes('/finance/2026-10/monthly_sales.xlsx'));
    await app.click('#run');
    await waitFor(() => app.runs.length === 1);
    const saved = app.calls.find(call => call.options.method === 'PUT' && call.url.startsWith('/api/report?'));
    assert.equal(JSON.parse(saved.options.body).configuration.steps.report.delivery_folder, '/finance/{period}');
    Object.assign(app.runs[0], { status: 'SUCCESS', deliveries: [{
      asset_id: 'report', status: 'failed', path: '/finance/2026-10/monthly_sales.xlsx', error: 'Folder unavailable',
    }] });
    await app.poll();
    await waitFor(() => app.byId('run-detail')?.textContent.includes('Delivery failed'));
    assert.match(app.byId('run-detail').textContent, /Folder unavailable/);
    app.runs[0].deliveries[0].issue = { severity: 'warning', code: 'delivery.folder',
      title: 'Delivery folder unavailable', message: 'The folder could not be reached.', suggestion: 'Check the network.' };
    await app.poll();
    assert.match(app.byId('run-detail').textContent, /Check the network/);
    assert.doesNotMatch(app.byId('run-detail').textContent, /Folder unavailable/);
    assert.equal(app.document.querySelector('.issue-count'), null);
    const retry = [...app.byId('run-detail').querySelectorAll('button')].find(button => button.textContent === 'Retry delivery');
    retry.click();
    await waitFor(() => app.byId('run-detail').textContent.includes('Delivered'));
    assert.doesNotMatch(app.byId('run-detail').textContent, /Check the network/);
    assert.ok(app.calls.some(call => call.url === '/api/runs/launch-one/deliveries/report/retry'));
    assert.equal(app.runs.length, 1);
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('invalid output preview prevents saving and can be reset to the default', async () => {
  const app = await openApp();
  try {
    await app.click('#report-folders');
    const layout = app.byId('output-template');
    assert.ok(layout);
    layout.value = '../{report}/{period}/{stage}';
    layout.dispatchEvent(new app.window.Event('input', { bubbles: true }));
    await waitFor(() => app.byId('output-preview-error')?.textContent.includes('Invalid folder layout'));
    assert.equal(app.byId('save-folder-settings').disabled, true);
    await app.click('#reset-output-layout');
    await waitFor(() => !app.byId('save-folder-settings').disabled);
    assert.equal(layout.value, '{report}/{period}/{stage}');
  } finally { app.close(); }
});

test('selecting a run shows its registered files instead of newer files for the same period', async () => {
  const app = await openApp(undefined, undefined, undefined, {
    outputFiles: [{ name: 'monthly_sales.xlsx', stage: 'reports', path: '/new/report.xlsx', url: '/api/output-files/new' }],
    historyFiles: [{ name: 'monthly_sales.xlsx', stage: 'reports', path: '/old/report.xlsx', url: '/api/output-files/old' }],
  });
  try {
    app.runs.push({ id: 'a'.repeat(32), backend: 'dagster-api', report_id: 'monthly_sales', report_location: 'local', month: '2026-10', status: 'SUCCESS', created_at: '2026-12-01T00:00:00Z', nodes: {}, logs: [] });
    await app.poll();
    await app.click('#tab-runs');
    await app.click(`[data-run="${'a'.repeat(32)}"]`);
    await waitFor(() => app.calls.some(call => call.url.includes(`run_id=${'a'.repeat(32)}`)));
    await waitFor(() => app.byId('run-detail')?.querySelector('a[href="/api/output-files/old"]'));
    assert.equal(app.byId('run-detail').querySelector('a[href="/api/output-files/new"]'), null);
  } finally { app.close(); }
});

test('older Outlook Mail settings keep a single subject and drop the account when saved', async () => {
  const app = await openApp(undefined, undefined, undefined, {
    mailSources: { close_mail: { outlook: { mailbox: 'reports@example.com', folder: 'Inbox', subject: 'Sales', on_multiple: 'error' } } },
  });
  try {
    await app.click('[aria-label="Configure close_mail"]');
    assert.equal(app.document.querySelector('[data-field="subject"]').value, 'Sales');
    assert.equal(app.document.querySelector('[data-field="exact_match"]').checked, true);
    await editSetting(app, 'date_from', '2026-10-01', 'input');
    await editSetting(app, 'date_to', '2026-09-30', 'input');
    await app.click('#save');
    await waitFor(() => app.document.body.textContent.includes('From date must be on or before To'));
    await editSetting(app, 'date_to', '', 'input');
    await app.click('#save');
    await waitFor(() => app.report.configuration.sources.close_mail.outlook.date_from === '2026-10-01');
    const mail = app.report.configuration.sources.close_mail.outlook;
    assert.deepEqual([...mail.subject], ['Sales']);
    assert.equal(mail.date_to, undefined);
    assert.equal(mail.mailbox, undefined);
    assert.equal(mail.on_multiple, undefined);
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('Assets distinguishes a failed refresh from the previous publication', async () => {
  const app = await openApp(undefined, undefined, undefined, {
    mailSources: { close_mail: { outlook: { folder: 'Inbox', subject: ['Sales'] } } },
    outputFiles: [{ name: 'Sales.msg', stage: 'sources', asset_id: 'source:close_mail',
      artifact_type: 'mail', path: '/output/Sales.msg', available: true, url: '/api/output-files/previous' }],
  });
  try {
    app.runs.push({ id: 'f'.repeat(32), backend: 'dagster-api', report_id: 'monthly_sales', report_location: 'local',
      month: '2026-10', status: 'FAILURE', created_at: '2026-12-01T00:00:00Z', nodes: { 'source:close_mail': 'FAILURE' }, logs: [] });
    await app.poll();
    await app.click('#tab-assets');
    const row = assetRow(app, 'close_mail');
    assert.match(row.textContent, /previous successful publication/i);
    assert.ok(row.querySelector('a[href="/api/output-files/previous"]'));
  } finally { app.close(); }
});

test('Outlook pairs source with folder and keeps the date range together', async () => {
  const app = await openApp(undefined, { settingsWidth: 240 }, undefined, {
    mailSources: { close_mail: { outlook: { folder: 'Inbox', subject: ['Sales'] } } },
  });
  try {
    await app.click('[aria-label="Configure close_mail"]');
    const field = key => app.document.querySelector('[data-field="' + key + '"]');
    for (const [first, second] of [['mail-mode', 'folder'], ['date_from', 'date_to']]) {
      const row = field(first).closest('.mail-row');
      assert.ok(row?.contains(field(second)));
      assert.equal(row.querySelectorAll('.field').length, 2);
      assert.equal(app.window.getComputedStyle(row).display, 'grid');
    }
    await editSetting(app, 'mail-mode', 'manual');
    assert.equal(field('folder'), null);
    assert.equal(field('require_match'), null);
    assert.equal(field('manual-msg').placeholder, 'message.msg');
  } finally { app.close(); }
});

test('When no email is found defaults to attachment fallbacks and saves both choices as booleans', async () => {
  const app = await openApp(undefined, undefined, undefined, {
    mailSources: { close_mail: { outlook: { folder: 'Inbox', subject: ['Sales'] } } },
  });
  try {
    await app.click('[aria-label="Configure close_mail"]');
    const select = app.document.querySelector('[data-field="require_match"]');
    assert.equal(select.tagName, 'SELECT');
    assert.match(select.labels[0].textContent, /When no email is found/);
    assert.deepEqual([...select.options].map(option => option.text), [
      'Continue with attachment fallbacks', 'Fail the mail node',
    ]);
    assert.equal(select.value, 'continue');
    await editSetting(app, 'require_match', 'fail');
    await app.click('#save');
    await waitFor(() => app.report.configuration.sources.close_mail.outlook.require_match === true);
    await editSetting(app, 'require_match', 'continue');
    await app.click('#save');
    await waitFor(() => app.report.configuration.sources.close_mail.outlook.require_match === false);
  } finally { app.close(); }
});

test('A saved required match still selects Fail the mail node', async () => {
  const app = await openApp(undefined, undefined, undefined, {
    mailSources: { close_mail: { outlook: { folder: 'Inbox', subject: ['Sales'], require_match: true } } },
  });
  try {
    await app.click('[aria-label="Configure close_mail"]');
    assert.equal(app.document.querySelector('[data-field="require_match"]').value, 'fail');
  } finally { app.close(); }
});

test('An optional mail miss shows No match on the workflow, Assets and Run Activity', async () => {
  const app = await openApp(undefined, undefined, undefined, {
    mailSources: { close_mail: { outlook: { folder: 'Inbox', subject: ['Sales'] } } },
  });
  try {
    const id = 'c'.repeat(32);
    app.runs.push({ id, backend: 'dagster-api', report_id: 'monthly_sales', report_location: 'local',
      month: '2026-10', status: 'SUCCESS', created_at: '2026-12-01T00:00:00Z', asset_id: 'source:close_mail',
      nodes: { 'source:close_mail': 'SUCCESS' }, asset_nodes: { 'source:close_mail': 'NO_MATCH' },
      mail_outcomes: { 'source:close_mail': 'no_match' }, logs: [] });
    await app.poll();
    assert.match(app.document.querySelector('[data-node="source:close_mail"] .node-state').textContent, /No match/);
    await app.click('#tab-assets');
    assert.match(assetRow(app, 'close_mail').textContent, /No match/);
    await app.click('#tab-runs');
    await app.click('[data-run="' + id + '"]');
    await waitFor(() => app.byId('run-detail')?.textContent.includes('No match'));
  } finally { app.close(); }
});

test('Manual-only mail can be saved without a placeholder subject', async () => {
  const app = await openApp(undefined, undefined, undefined, {
    mailSources: { close_mail: { outlook: { folder: 'Inbox', subject: [''] } } },
  });
  try {
    await app.click('[aria-label="Configure close_mail"]');
    await editSetting(app, 'mail-mode', 'manual');
    await waitFor(() => app.document.querySelector('[data-mail-folder]')?.textContent.includes('/2026-10/sources'));
    await editSetting(app, 'manual-msg', 'approved.msg', 'input');
    await app.click('#save');
    await waitFor(() => app.report.configuration.sources.close_mail.outlook.manual_overrides?.length === 1);
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('Mail override stays with its selected period and refresh is a one-time request', async () => {
  const app = await openApp(undefined, undefined, undefined, {
    mailSources: { close_mail: { outlook: { folder: 'Inbox', subject: ['Sales'] } } },
  });
  try {
    await app.click('[aria-label="Configure close_mail"]');
    await editSetting(app, 'mail-mode', 'manual', 'change');
    await editSetting(app, 'manual-msg', 'July close.msg', 'input');
    await app.click('#save');
    await waitFor(() => app.report.configuration.sources.close_mail.outlook.manual_overrides?.length === 1);
    const settings = app.report.configuration.sources.close_mail.outlook;
    assert.equal(settings.manual_overrides[0].period, '2026-10');
    assert.equal(settings.manual_overrides[0].filename, 'July close.msg');
    assert.equal(settings.subject[0], 'Sales');
    await editInput(app, '#month', '2026-07', 'change');
    assert.equal(app.document.querySelector('[data-field="mail-mode"]').value, 'automatic');
    await app.click('#refresh-mail');
    await waitFor(() => app.calls.some(c => c.url === '/api/runs' && c.options.method === 'POST'));
    const request = JSON.parse(app.calls.find(c => c.url === '/api/runs' && c.options.method === 'POST').options.body);
    assert.equal(request.refresh_mail, true);
    assert.equal(request.asset_id, 'source:close_mail');
    assert.equal(request.month, '2026-07');
    assert.equal(settings.refresh_mail, undefined);
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('Assets shows metadata and HTML from the same cached manual message', async () => {
  const mail = { stage: 'sources', asset_id: 'source:close_mail', source_origin: 'manual_msg',
    cached: true, mail_revision: 'current', available: true };
  const app = await openApp(undefined, undefined, undefined, {
    mailSources: { close_mail: { outlook: { folder: 'Inbox', subject: ['Sales'] } } },
    outputFiles: [
      { ...mail, artifact_type: 'html', mail_role: 'body', name: 'Sales.html', path: '/out/Sales.html', url: '/body' },
      { ...mail, artifact_type: 'mail', mail_role: 'metadata', name: 'Sales.json', path: '/out/Sales.json', url: '/metadata' },
    ],
  });
  try {
    await app.click('#tab-assets');
    const row = assetRow(app, 'close_mail');
    assert.ok(row.querySelector('a[download][href="/metadata"]'));
    assert.ok(row.querySelector('a[download][href="/body"]'));
    assert.match(row.textContent, /Manual MSG/);
    assert.match(row.textContent, /cached/i);
    assert.doesNotMatch(row.textContent, /Network fallback/);
  } finally { app.close(); }
});

test('Assets distinguishes a fallback in Sources from a UNC fallback', async () => {
  const app = await openApp(undefined, undefined, undefined, {
    mailSources: {
      close_mail: { outlook: { folder: 'Inbox', subject: ['Sales'] } },
      sales: { attachment: { mail: 'close_mail', filename: 'sales.xlsx', output_filename: 'sales.xlsx' } },
    },
    outputFiles: [{ name: 'sales.xlsx', stage: 'sources', asset_id: 'source:sales', attachment_revision: 'a',
      source_origin: 'network_fallback', fallback_location: 'sources', path: '/output/sales.xlsx', url: '/fallback', available: true }],
  });
  try {
    await app.click('#tab-assets');
    assert.match(assetRow(app, 'sales').textContent, /Sources fallback/);
  } finally { app.close(); }
});

test('Assets labels a superseded attachment after mail refresh', async () => {
  const app = await openApp(undefined, undefined, undefined, {
    mailSources: {
      close_mail: { outlook: { folder: 'Inbox', subject: ['Sales'] } },
      sales: { attachment: { mail: 'close_mail', filename: 'sales.xlsx', output_filename: 'sales.xlsx' } },
    },
    outputFiles: [{ name: 'sales.xlsx', stage: 'sources', asset_id: 'source:sales', attachment_revision: 'a',
      mail_status: 'superseded', path: '/output/sales.xlsx', url: '/previous', available: true }],
  });
  try {
    await app.click('#tab-assets');
    assert.match(assetRow(app, 'sales').textContent, /belongs to an earlier email/);
  } finally { app.close(); }
});

test('Assets opens and downloads the message using its actual subject', async () => {
  const mail = {
    name: 'RE - Sales close.msg', stage: 'sources', asset_id: 'source:close_mail',
    artifact_type: 'mail', path: '/sandbox/output/monthly_sales/2026-10/sources/RE - Sales close.msg',
    url: '/api/output-files/mail', open_url: '/api/output-files/mail/open', available: true,
  };
  const app = await openApp(undefined, undefined, undefined, {
    mailSources: { close_mail: { outlook: { folder: 'Inbox', subject: ['Sales'], exact_match: false } } },
    outputFiles: [mail],
  });
  try {
    await app.click('#tab-assets');
    const row = [...app.document.querySelectorAll('#assets-view tbody tr')]
      .find((row) => row.textContent.includes('close_mail'));
    const button = row.querySelector('.open-file');
    assert.equal(button?.textContent, mail.name);
    assert.equal(row.querySelector('a[download]').getAttribute('href'), mail.url);
    button.click();
    await waitFor(() => app.calls.some(({ url, options }) => url === mail.open_url && options.method === 'POST'));
  } finally { app.close(); }
});

test('Outlook source provenance follows the displayed workbook set and historical run', async () => {
  const oldRun = 'a'.repeat(32);
  const outlookRun = 'b'.repeat(32);
  const outputs = (origin, runId) => ['sales', 'inventory'].map((key) => ({
    name: `${key}.xlsx`, stage: 'sources', asset_id: `source:${key}`,
    path: `/${origin}/${key}.xlsx`, url: `/api/output-files/${origin}-${key}`,
    run_id: runId, attachment_revision: `${origin}-${key}`, source_origin: origin, published_at: 1_785_000_000_000_000_000,
    ...(origin === 'outlook' ? { email_archive_path: '/sandbox/email/sales.msg' } : {}),
  }));
  const app = await openApp(undefined, undefined, undefined, {
    mailSources: {
      close_mail: { outlook: { mailbox: 'reports@example.com', folder: 'Inbox', subject: 'Sales' } },
      sales: { attachment: { mail: 'close_mail', filename: 'sales.xlsx', output_filename: 'sales.xlsx' } },
      inventory: { attachment: { mail: 'close_mail', filename: 'inventory.xlsx', output_filename: 'inventory.xlsx' } },
    },
    outputFiles: outputs('outlook', outlookRun),
    historyFiles: outputs('network_fallback', oldRun),
  });
  try {
    await app.click('#tab-assets');
    const assets = app.byId('assets-view');
    assert.match(assets.textContent, /Retrieved from: Outlook email/);
    assert.match(assets.textContent, /Saved message:.*sales\.msg/);
    assert.ok(assets.querySelector('a[href="/api/output-files/outlook-sales"]'));
    assert.ok(assets.querySelector('a[href="/api/output-files/outlook-inventory"]'));
    app.runs.push({ id: oldRun, backend: 'dagster-api', report_id: 'monthly_sales', report_location: 'local',
      month: '2026-10', status: 'SUCCESS', created_at: '2026-12-01T00:00:00Z', nodes: {}, logs: [] });
    await app.poll();
    await app.click('#tab-runs');
    await app.click(`[data-run="${oldRun}"]`);
    await waitFor(() => app.byId('run-detail')?.textContent.includes('Retrieved from: Network fallback'));
    assert.match(app.byId('run-detail').textContent, /No matching Outlook email/);
    assert.doesNotMatch(app.byId('run-detail').textContent, /Saved message:/);
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('output preview includes the shared namespace for a shared report', async () => {
  const app = await openApp(undefined, undefined, undefined, { shared: true });
  try {
    await app.click('#report-folders');
    await waitFor(() => app.byId('output-path-preview')?.textContent.includes('/sandbox/output/shared/monthly_sales/2026-10/reports/monthly_sales.xlsx'));
    const proposal = JSON.parse(app.calls.find(call => call.url === '/api/output-preview').options.body);
    assert.equal(proposal.location, 'shared');
  } finally { app.close(); }
});

test('polling adds files published after a run was selected', async () => {
  const historyFiles = [];
  const app = await openApp(undefined, undefined, undefined, { historyFiles });
  try {
    await app.click('#run');
    historyFiles.push({ name: 'summary.xlsx', stage: 'processed', path: '/custom/summary.xlsx', url: '/api/output-files/arrived' });
    app.runs[0].status = 'SUCCESS';
    await app.poll();
    await waitFor(() => app.byId('run-detail')?.querySelector('a[href="/api/output-files/arrived"]'));
  } finally { app.close(); }
});

test('conflicting shared edits keep the draft and can be saved to a local copy', async () => {
  const app = await openApp(undefined, undefined, undefined, { shared: true, conflictOnSave: true });
  try {
    await app.click('[aria-label="Configure summary"]');
    const sql = app.byId('model-sql');
    sql.value = 'select 999 as local_experiment';
    sql.dispatchEvent(new app.window.Event('input', { bubbles: true }));
    await app.click('#save');
    assert.match(app.byId('notice').textContent, /changed/);
    assert.equal(app.byId('model-sql').value, 'select 999 as local_experiment');
    assert.ok(app.byId('reload-report'));
    await app.click('#save-local-copy');
    app.byId('name-form').dispatchEvent(new app.window.Event('submit', { bubbles: true, cancelable: true }));
    await waitFor(() => !app.byId('name-dialog'));
    await tick();
    const copy = app.calls.find((call) => call.url === '/api/reports');
    const payload = JSON.parse(copy.options.body);
    assert.equal(payload.location, 'local');
    assert.equal(payload.copy_from_location, 'shared');
    assert.equal(payload.draft.sql.summary, 'select 999 as local_experiment');
    assert.match(app.byId('report-location').textContent, /Local/);
    assert.equal(app.reports.get('shared/monthly_sales').sql.summary, 'select * from inputs.sales');
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('Connected tables follow report edges, expose copyable expressions and persist no SQL maps', async () => {
  const app = await openApp();
  try {
    await app.click('[aria-label="Configure summary"]');
    await editSetting(app, 'target_table', 'processed.summary', 'input');
    assert.equal(app.document.querySelector('[data-field="expected_output"]').value, 'table');
    await editSetting(app, 'expected_output', 'single_row');
    await app.click('[aria-label="Configure report"]');
    const tables = () => app.document.querySelector('[aria-label="Available tables"]');
    assert.match(tables().textContent, /processed.summary/);
    assert.match(tables().textContent, /Single row/);
    assert.doesNotMatch(tables().textContent, /inputs.sales/);
    assert.equal(app.byId('add-binding'), null);
    assert.equal(app.document.querySelector('[data-field="missing_output"]').value, '');
    await editSetting(app, 'missing_output', 'error');
    await app.click('[data-dependency="raw"]');
    assert.match(tables().textContent, /for row in data.raw/);
    assert.match(tables().textContent, /{{ row.region }}/);
    let copied;
    Object.defineProperty(app.window.navigator, 'clipboard', {value: {writeText: async text => { copied = text; }}});
    await app.click('[data-table="inputs.sales"] [data-copy-expression]');
    assert.match(copied, /for row in data.raw/);
    await app.click('[data-dependency="raw"]');
    assert.doesNotMatch(tables().textContent, /inputs.sales/);
    await app.click('#save');
    assert.equal(app.report.configuration.steps.summary.expected_output, 'single_row');
    assert.equal(app.report.configuration.steps.report.missing_output, 'error');
    assert.deepEqual(app.report.configuration.steps.report.depends_on, ['summary']);
    assert.ok(!Object.keys(app.report.configuration.steps.report).some(key => key.endsWith('_bindings')));
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('Connected tables use resolved period headers only from successful runs for the current selection', async () => {
  const app = await openApp(undefined, undefined, undefined, {
    importColumns: ['region', 'Sales {{ reporting_period.calendar_end:MMDD }}'],
  });
  try {
    await app.click('[aria-label="Configure report"]');
    await app.click('[data-dependency="raw"]');
    const table = () => app.document.querySelector('[data-table="inputs.sales"]').textContent;
    assert.doesNotMatch(table(), /reporting_period/);
    const run = (id, month, status, column) => ({
      id, report_id: 'monthly_sales', month, status, nodes: { raw: status },
      table_schemas: {raw: {table: 'inputs.sales', columns: ['region', column]}},
    });
    app.runs.unshift(
      run('failed', '2026-10', 'FAILURE', 'Failed column'),
      run('other', '2026-09', 'SUCCESS', 'Sales 0930'),
      run('ok', '2026-10', 'SUCCESS', 'Sales 1031'),
    );
    await app.poll();
    assert.ok(table().includes('row["Sales 1031"]'));
    assert.doesNotMatch(table(), /0930|Failed column/);
  } finally { app.close(); }
});

test('Connected tables use discovered columns for the selected run and hide disconnected inputs', async () => {
  const app = await openApp();
  try {
    await app.click('[aria-label="Configure summary"]');
    await editSetting(app, 'expected_output', 'single_row');
    await app.click('[aria-label="Configure report"]');
    app.runs.unshift({ id:'schema', report_id:'monthly_sales', month:app.byId('month').value, status:'SUCCESS',
      nodes:{summary:'SUCCESS'}, table_schemas:{summary:{table:'processed.metrics',columns:['amount','total sales']}}});
    await app.poll();
    const tables = app.document.querySelector('[aria-label="Available tables"]');
    assert.match(tables.textContent, /data.summary.amount/);
    assert.ok(tables.textContent.includes('data.summary["total sales"]'));
    let copied;
    Object.defineProperty(app.window.navigator, 'clipboard', {value: {writeText: async text => { copied = text; }}});
    await app.click('[data-table="processed.metrics"] [data-copy-expression]');
    assert.equal(copied, '{{ data.summary.amount }}');
    await app.click('[data-dependency="summary"]');
    assert.match(tables.textContent, /Connect/);
    assert.doesNotMatch(tables.textContent, /processed.metrics/);
  } finally { app.close(); }
});

test('source add-ons appear in Add node, reopen with saved settings and filter Excel sources', async () => {
  const { addons } = JSON.parse(readFileSync(new URL('../../examples/source_addons/addons.json', import.meta.url)));
  const outputFiles = [{
    name: 'Sales_20261031.xls', stage: 'sources', asset_id: 'source:period_book',
    path: '/exports/Sales_20261031.xls', url: '/api/output-files/named', available: true,
  }];
  const app = await openApp(undefined, undefined, undefined, { addons, outputFiles });
  try {
    for (const [id, label, key, value] of [
      ['period_json', 'Period JSON', 'payload', '[42]'],
      ['period_book', 'Period workbook', 'region', 'South'],
    ]) {
      await app.click('#add-step');
      const selector = `[data-add="${id}"]`;
      assert.equal(app.document.querySelector(selector).textContent, label);
      assert.ok(app.document.querySelector('.choice-group[aria-label="Sources"] ' + selector));
      await app.click(selector);
      app.byId('new-name').value = id;
      app.byId('new-name').dispatchEvent(new app.window.Event('input', { bubbles: true }));
      app.byId('name-form').dispatchEvent(new app.window.Event('submit', { bubbles: true, cancelable: true }));
      await tick();
      assert.ok(app.document.querySelector(`[data-node="source:${id}"]`));
      const input = app.document.querySelector(`[data-addon-field="${key}"]`);
      input.value = value;
      input.dispatchEvent(new app.window.Event('input', { bubbles: true }));
    }
    await app.click('#save');
    await waitFor(() => app.report.configuration.sources.period_book);
    await app.click('[data-report="monthly_sales"]');
    for (const [name, key, value] of [['period_json', 'payload', '[42]'], ['period_book', 'region', 'South']]) {
      await app.click(`[aria-label="Configure ${name}"]`);
      assert.equal(app.document.querySelector(`[data-addon-field="${key}"]`).value, value);
      assert.equal(app.document.querySelector('[data-field="path"]'), null);
    }
    await app.click('[aria-label="Configure raw"]');
    const choices = [...app.document.querySelectorAll('[data-field="source"] option')].map(option => option.value);
    assert.equal('output_format' in app.report.configuration.sources.period_book.addon, false);
    const node = app.document.querySelector('[data-node="source:period_book"]');
    assert.doesNotMatch(node.textContent, /period_book\.xls/);
    assert.match(node.textContent, /XLS \/ XLSX/);
    assert.ok(choices.includes('period_book'));
    assert.ok(!choices.includes('period_json'));
    assert.ok(!choices.includes('step:report')); // Would create a cycle.
    const edgeCount = app.document.querySelectorAll('.edge').length;
    await app.click('[data-node="source:period_json"] .port-out');
    await app.click('[data-node="raw"] .port-in');
    assert.match(app.byId('notice').textContent, /period_json.*json.*raw.*xls, xlsx/);
    assert.equal(app.document.querySelectorAll('.edge').length, edgeCount);
    assert.equal(app.document.querySelector('[data-field="source"]').value, 'sales_pack');
    await app.click('#tab-assets');
    assert.equal(assetRow(app, 'period_book').querySelector('a[href="/api/output-files/named"]')?.textContent, outputFiles[0].name);
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('a missing source add-on keeps its settings and published file accessible', async () => {
  const app = await openApp(undefined, undefined, undefined, {
    mailSources: { feed: { addon: { id: 'lost_source', settings: { key: 'my value' } } } },
    outputFiles: [{ stage: 'sources', asset_id: 'source:feed', name: 'feed.json', path: '/sources/feed.json', url: '/api/output-files/feed' }],
  });
  try {
    await app.click('[aria-label="Configure feed"]');
    assert.match(app.byId('inspector').textContent, /lost_source.*unavailable/i);
    assert.match(app.byId('inspector').textContent, /my value/);
    assert.equal(app.byId('run-asset').disabled, true);
    assert.equal(app.document.querySelector('[data-node="source:feed"] .node-category').textContent, 'lost_source');
    await app.click('#tab-assets');
    assert.ok(app.document.querySelector('a[href="/api/output-files/feed"]'));
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('workplace settings defaults, validation, and published previews use the manifest', async () => {
  const outputFiles = [];
  const app = await openApp(undefined, undefined, undefined, {
    addons: [{
      id: 'toString', label: 'Workplace transform', output: 'processed_workbook',
      settings: [
        { key: 'operation', label: 'Operation', kind: 'select', options: ['copy', 'sum'], default: 'copy' },
        { key: 'enabled', label: 'Enabled', kind: 'checkbox', default: true },
        { key: 'description', label: 'Description', kind: 'text', required: true },
      ],
    }],
    outputFiles,
  });
  try {
    await app.click('#add-step');
    assert.ok(app.document.querySelector('.choice-group[aria-label="Processing"] [data-add="toString"]'));
    await app.click('[data-add="toString"]');
    assert.equal(app.byId('new-name').placeholder, 'my_node');
    app.byId('new-name').value = 'workplace';
    app.byId('new-name').dispatchEvent(new app.window.Event('input', { bubbles: true }));
    app.byId('name-form').dispatchEvent(new app.window.Event('submit', { bubbles: true, cancelable: true }));
    await waitFor(() => app.document.querySelector('[data-node="workplace"]'));
    const operation = app.document.querySelector('[data-addon-field="operation"]');
    assert.equal(operation.value, 'copy');
    operation.value = 'sum';
    operation.dispatchEvent(new app.window.Event('change', { bubbles: true }));
    await app.click('[data-addon-field="enabled"]');
    await app.click('#save');
    assert.match(app.byId('notice').textContent, /Enter a value for Description/);
    const description = app.document.querySelector('[data-addon-field="description"]');
    description.value = 'Workplace copy';
    description.dispatchEvent(new app.window.Event('input', { bubbles: true }));
    await app.click('#save');
    await waitFor(() => app.report.configuration.steps.workplace);
    assert.equal(app.report.configuration.steps.workplace.operation, 'sum');
    assert.equal(app.report.configuration.steps.workplace.enabled, false);
    assert.equal(app.report.configuration.steps.workplace.description, 'Workplace copy');
    await app.click('#tab-assets');
    const row = assetRow(app, 'workplace');
    assert.match(row.textContent, /No file yet/);
    assert.equal(row.querySelector('a'), null);
    outputFiles.push({
      asset_id: 'workplace', stage: 'processed', name: 'workplace.xlsx',
      path: '/published/workplace.xlsx', url: '/api/output-files/workplace',
    });
    await app.poll();
    assert.ok(assetRow(app, 'workplace').querySelector('a[href="/api/output-files/workplace"]'));
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('a workplace panel built for a different manifest falls back to standard settings', async () => {
  const app = await openApp(undefined, undefined, undefined, {
    unavailableAddon: true,
    addonsDigest: 'different-registry',
    addons: [{
      id: 'workplace_transform', label: 'Workplace transform', panel: true,
      settings: [{ key: 'operation', label: 'Operation', kind: 'text' }],
    }],
  });
  try {
    await app.click('[aria-label="Configure summary"]');
    assert.match(app.byId('inspector').textContent, /custom panel is unavailable for this manifest/i);
    assert.equal(app.document.querySelector('[data-addon-field="operation"]').value, 'saved operation');
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('a saved unavailable workplace node is readable and removable', async () => {
  const app = await openApp(undefined, undefined, undefined, { unavailableAddon: true });
  try {
    await app.click('[aria-label="Configure summary"]');
    assert.match(app.byId('inspector').textContent, /workplace_transform.*unavailable/i);
    assert.match(app.byId('inspector').textContent, /saved operation/);
    assert.equal(app.byId('run-asset').disabled, true);
    await app.click('#delete-node');
    assert.equal(app.document.querySelector('[data-node="summary"]'), null);
    await app.click('#save');
    await waitFor(() => !app.report.configuration.steps.summary);
    assert.deepEqual(app.errors, []);
  } finally { app.close(); }
});

test('shared node controls require two variants and persist through save and batch review', async () => {
  for (const variants of [[], ['A'], ['A', 'B']]) {
    const app = await openApp(undefined, undefined, undefined, {variants});
    try {
      await app.click('[data-node="raw"] .node-select');
      const scope = '#inspector [data-field="scope"]';
      assert.equal(Boolean(app.document.querySelector(scope)), variants.length > 1);
      if (variants.length < 2) continue;
      app.window.confirm = () => false;
      await app.click(scope);
      assert.equal(app.document.querySelector(scope).checked, false);
      app.window.confirm = () => true;
      await app.click(scope);
      assert.equal(app.document.querySelectorAll('.shared-badge').length, 2);
      assert.equal(app.byId('refresh-shared').checked, false);
      await app.click('#save');
      await waitFor(() => app.report.configuration.steps.raw.scope === 'shared');
      assert.equal(app.report.configuration.sources.sales_pack.scope, 'shared');
      await app.click('.nav-button[title="Reports"]');
      await app.click('[data-report-select="monthly_sales"][data-location="local"]');
      await app.click('#review-batch');
      await app.click('[data-refresh-shared="monthly_sales"]');
      await app.click('#submit-batch');
      const request = app.calls.find(({url,options}) => url === '/api/run-batches' && options.method === 'POST');
      assert.equal(JSON.parse(request.options.body).reports[0].refresh_shared, true);
      assert.deepEqual(app.errors, []);
    } finally { app.close(); }
  }
});
