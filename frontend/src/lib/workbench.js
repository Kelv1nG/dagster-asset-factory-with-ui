import { addonDefaults, addonFor, nodeType, parseAddonField, validateAddonSettings } from './addons.mjs';
import { api, outputsUrl, reportUrl } from './api.js';
import { changeScope, connect, disconnect, nodeChoice, nodesFor, edgesFor, layoutFor, removeNode, renameNode, API_CHOICE, compatible, OUTLOOK_CHOICE, ATTACHMENT_CHOICE, isWorkbookSource, validateConnections } from './graph.mjs';
import { periodFor, PERIOD_TYPES } from './periods.mjs';
import { EXCEL_SELECTORS, FIELD_LABELS, apiOrigin, columnPatternError, excelOutputColumns, excelSelectionMode, headerRangeError, normalizeExcelHeader, parseSetting, individualValuesError, stopBodyMode, templateDestinationError } from './settings.js';

const imports = ['excel_table', 'email_table', 'json_table'];
const tableSteps = [...imports, 'dbt_table'];

export function canOpenReport(report) {
  return !report.compatibility || report.compatibility.status === 'current';
}

export function compatibilityLabel(status) {
  return ({
    current: 'Ready',
    older: 'Upgrade required',
    newer: 'Newer Workbench required',
    unversioned: 'Unsupported configuration',
    invalid: 'Invalid configuration',
  })[status] || 'Invalid configuration';
}

export function createWorkbench() {
  let selectedPeriod = null;
  const model = {
    workspace: null,
    inspection: null,
    reportId: '',
    reportLocation: 'local',
    reportPath: '',
    reportWritable: true,
    revision: null,
    conflict: false,
    foldersOpen: false,
    executionSettingsOpen: false,
    config: null,
    inferredCheckInputs: {},
    checkErrors: {},
    sql: {},
    layout: {},
    selected: null,
    selectedAssetIds: [],
    missingAssetIds: [],
    month: periodFor('monthly'),
    variantScope: null,
    refreshShared: false,
    browseVariant: null,
    variantError: '',
    view: 'workflow',
    dirty: false,
    working: false,
    canceling: false,
    polling: false,
    runs: [],
    outputs: [],
    selectedRun: null,
    historyOutputs: [],
    invalidValues: {},
    notice: '',
    noticeIssues: [],
    connectionWarning: '',
    noticeKind: 'error',
    toast: '',
    dialog: null,
    activityOpen: true,
  };
  let toastTimer;
  let refreshVersion = 0;
  let pendingVariantBatch;
  const extractionDrafts = new WeakMap();

  const currentRun = () => model.runs.find(
    (run) => run.report_id === model.reportId && run.month === model.month
      && (run.report_location || 'local') === model.reportLocation
      && (run.variant || null) === model.browseVariant,
  );
  const isActive = (run) => ['QUEUED', 'RUNNING', 'CANCELING'].includes(run?.status);
  const activeRun = () => {
    const viewed = model.runs.find((run) => run.id === model.selectedRun) || currentRun();
    return isActive(viewed) ? viewed : model.runs.find(isActive);
  };

  function notify(message = '', kind = 'error', issues = []) {
    model.notice = message;
    model.noticeIssues = issues;
    model.noticeKind = kind;
  }

  function toast(message) {
    clearTimeout(toastTimer);
    model.toast = message;
    toastTimer = setTimeout(() => { model.toast = ''; }, 3500);
  }

  function clearSelection() {
    if (model.missingAssetIds.length) notify();
    model.selectedAssetIds = [];
    model.missingAssetIds = [];
  }

  function toggleAsset(id) {
    if (model.working || activeRun()) return;
    if (model.missingAssetIds.length) notify();
    const ids = model.selectedAssetIds;
    model.selectedAssetIds = ids.includes(id) ? ids.filter(key => key !== id) : [...ids, id];
    model.missingAssetIds = [];
  }

  function addMissingAssets() {
    if (model.working || activeRun()) return;
    model.selectedAssetIds = [...new Set([...model.selectedAssetIds, ...model.missingAssetIds])];
    model.missingAssetIds = [];
    notify();
  }

  let checkTimer, checkVersion = 0, lastCheckDraft = '';

  function refreshCheckInputs(saved) {
    const { steps = {}, checks = {} } = model.config || {};
    const queries = Object.fromEntries(Object.entries(checks).flatMap(([target, rules]) =>
      Object.entries(rules).map(([name, rule]) => [target + ':' + name, rule.sql])));
    const tables = Object.fromEntries(Object.entries(steps)
      .filter(([, step]) => step.target_table).map(([id, step]) => [id, step.target_table]));
    const draft = { tables, checks: queries };
    const signature = Object.keys(queries).length ? JSON.stringify(draft) : '';
    if (!saved && signature === lastCheckDraft) return;
    lastCheckDraft = signature;
    const version = ++checkVersion;
    clearTimeout(checkTimer);
    model.inferredCheckInputs = saved?.inferred_check_inputs || {};
    model.checkErrors = saved?.check_errors || {};
    if (saved || !signature) return;
    checkTimer = setTimeout(async () => {
      try {
        const result = await api('/api/checks/dependencies', 'POST', draft);
        if (version !== checkVersion) return;
        model.inferredCheckInputs = result.inferred_check_inputs;
        model.checkErrors = result.check_errors;
      } catch (error) {
        if (version !== checkVersion) return;
        model.checkErrors = Object.fromEntries(Object.keys(queries).map(key =>
          [key, 'Could not check dependencies. Save to validate the SQL.']));
      }
    }, 250);
  }

  function changed() {
    model.dirty = true;
    refreshCheckInputs();
  }

  async function perform(action) {
    if (model.working) return;
    // Pending polls describe the state before this action and must not replace
    // a newly queued run or a newly selected report when they finish later.
    refreshVersion += 1;
    model.working = true;
    notify();
    try {
      return await action();
    } catch (error) {
      model.conflict = error.status === 409 && (!error.code || error.code === 'report_conflict');
      notify(error.message, 'error', error.issues);
    } finally {
      model.working = false;
    }
  }

  async function refreshRuns() {
    const version = ++refreshVersion;
    const { reportId, month, reportLocation, browseVariant } = model;
    const selectedId = model.selectedRun;
    const [runs, outputs] = await Promise.all([
      api('/api/runs'),
      model.config ? api(outputsUrl(reportId, month, reportLocation, undefined, browseVariant)) : [],
    ]);
    const selected = selectedId && runs.find((run) => run.id === selectedId);
    const history = selected ? await api(outputsUrl(selected.report_id, selected.month,
      selected.report_location || 'local', selected.backend === 'dagster-api' ? selected.id : undefined,
      selected.variant)) : [];
    if (version !== refreshVersion || reportId !== model.reportId || month !== model.month
      || reportLocation !== model.reportLocation) return;
    model.runs = runs;
    model.connectionWarning = '';
    model.outputs = outputs;
    if (model.selectedRun === selectedId) model.historyOutputs = history;
  }

  async function loadReport(reportId, location = 'local') {
    const [report, workspace] = await Promise.all([
      api(reportUrl(reportId, location)),
      api('/api/workspace'),
    ]);
    model.inspection = null;
    model.reportId = reportId;
    model.reportLocation = report.location || location;
    model.reportPath = report.path || '';
    model.reportWritable = report.writable !== false;
    model.revision = report.revision;
    model.conflict = false;
    model.workspace = workspace;
    model.config = report.configuration;
    refreshCheckInputs(report);
    // Earlier single-cell imports used a separate type map and defaulted to "value".
    for (const step of Object.values(model.config.steps)) {
      if (step.type !== 'excel_table' || !step.single_value) continue;
      const output = step.single_value.output ?? 'value';
      const lookup = { ...step.single_value, output };
      const kind = step.column_types?.[output];
      if (kind) lookup.data_type = kind;
      step.individual_values = [lookup];
      delete step.single_value;
      delete step.column_types;
    }
    clearSelection();
    model.variantScope = null;
    model.refreshShared = false;
    model.browseVariant = model.config.variants?.[0] || null;
    model.variantError = '';
    model.month = periodFor(report.configuration.period_type || 'monthly', selectedPeriod);
    model.sql = report.sql;
    model.layout = report.layout;
    model.config.steps ||= {};
    for (const source of Object.values(model.config.sources || {})) {
      if (source.addon) source.addon.settings ??= {};
      if (source.outlook) {
        const mail = source.outlook;
        delete mail.mailbox;
        delete mail.on_multiple;
        mail.folder ??= 'Inbox';
        if (!Array.isArray(mail.subject)) mail.subject = [mail.subject || ''];
        if (!mail.subject.length) mail.subject = [''];
        mail.exact_match ??= true;
      }
    }
    model.selected = model.config.steps.raw ? 'raw' : Object.keys(model.config.steps)[0] || nodesFor(model.config)[0]?.id;
    model.selectedRun = null;
    model.invalidValues = {};
    model.dirty = false;
    await refreshRuns();
    if (workspace.warnings?.length) notify(workspace.warnings.join('\n'));
  }

  async function showWorkspace(workspace, preferred) {
    model.workspace = workspace;
    model.inspection = null;
    const target = preferred && canOpenReport(preferred) ? preferred : workspace.reports.find(canOpenReport);
    if (target) return loadReport(target.id, target.location || 'local');
    model.reportId = '';
    model.config = null;
    refreshCheckInputs();
    model.dirty = false;
    model.selectedRun = null;
    if (workspace.reports.length) model.view = 'catalog';
    await refreshRuns();
    if (workspace.warnings?.length) notify(workspace.warnings.join('\n'));
  }

  function destinationOwner(name, value) {
    return Object.entries(model.config.steps).find(([otherName, step]) => otherName !== name
      && tableSteps.includes(step.type)
      && typeof step.target_table === 'string'
      && step.target_table.toLowerCase() === value.toLowerCase())?.[0];
  }

  function reconcileDestinationDrafts() {
    for (const [key, text] of Object.entries(model.invalidValues)) {
      if (!key.endsWith(':target_table')) continue;
      const name = key.slice(0, -':target_table'.length);
      const step = model.config.steps[name];
      if (!step || !tableSteps.includes(step.type)) continue;
      let value;
      try {
        value = parseSetting('target_table', text);
      } catch {
        continue;
      }
      if (destinationOwner(name, value)) continue;
      step.target_table = value;
      delete model.invalidValues[key];
    }
  }

  function draft() {
    reconcileDestinationDrafts();
    if (Object.keys(model.invalidValues).length) {
      throw new Error('Correct the highlighted settings before saving.');
    }
    const sources = model.config.sources || {};
    if (!Object.keys(model.config.steps).length && !Object.values(sources).some((source) => source.api || source.outlook || source.attachment || source.addon)) {
      throw new Error('Add at least one processing step before saving.');
    }
    for (const [name, source] of Object.entries(sources)) {
      if (source.api && !apiOrigin(source.api.url)) throw new Error(name + ' needs an HTTPS URL without query parameters.');
      if (source.addon) {
        const addon = addonFor(model.workspace?.addons, source.addon.id);
        if (addon) validateAddonSettings(addon, source.addon.settings);
      }
      if (source.outlook) {
        const { folder, subject, date_from, date_to, manual_overrides = [] } = source.outlook;
        for (const item of manual_overrides) {
          if (!/^[^.<>:"/\\|?*][^<>:"/\\|?*]*\.msg$/i.test(item.filename || '')) {
            throw new Error(name + ' needs a plain .msg filename for ' + item.period + (item.variant ? ' / ' + item.variant : ''));
          }
        }
        const manualOnly = manual_overrides.length && subject.length === 1 && !subject[0];
        if (!folder?.trim() || !subject.length || (!manualOnly && subject.some((text) => !text.trim()))) {
          throw new Error(`${name}: Enter an Outlook folder and fill in each subject.`);
        }
        const literalDate = (text, label) => {
          const value = text?.trim();
          if (!value || value.includes('{{')) return null;
          const date = new Date(value);
          if (!/^\d{4}-\d{2}-\d{2}$/.test(value) || !Number.isFinite(date.valueOf()) ||
              date.toISOString().slice(0, 10) !== value) {
            throw new Error(`${name}: Outlook ${label} must be YYYY-MM-DD or a period expression.`);
          }
          return value;
        };
        const start = literalDate(date_from, 'From');
        const end = literalDate(date_to, 'To');
        if (start && end && start > end) throw new Error(`${name}: Outlook From date must be on or before To.`);
      }
      if (source.attachment) {
        if (!sources[source.attachment.mail]?.outlook) throw new Error(`${name}: Connect an Outlook Mail source.`);
        if (!source.attachment.filename?.trim()) {
          throw new Error(`${name}: Enter an attachment filename.`);
        }
      }
    }
    validateConnections(model.config, model.workspace?.node_types);
    const shared = new Set(sharedNodes().map(node => node.id));
    for (const {source, target} of edgesFor(model.config)) {
      if (shared.has(target) && !shared.has(source)) {
        throw new Error(target + ' uses ' + source + '. Share the upstream node or clear Share across variants on ' + target + '.');
      }
    }
    const destinations = new Map();
    for (const [name, settings] of Object.entries(model.config.steps)) {
      const addon = addonFor(model.workspace?.addons, settings.type);
      if (addon) validateAddonSettings(addon, settings);
      if (settings.type === 'excel_report' && ['table_bindings', 'row_bindings', 'scalar_bindings'].some(key => Object.hasOwn(settings, key))) {
        throw new Error(`${name}: Move legacy SQL bindings to transformation nodes and remove the binding maps in defs.yaml before saving.`);
      }
      if (settings.type === 'excel_report') {
        for (const id of settings.depends_on || []) {
          const error = templateDestinationError(id, model.config.steps[id]?.target_table);
          if (error) throw new Error(`${name}: ${error}`);
        }
      }
      if (settings.type === 'email_table') {
        const parent = settings.depends_on?.[0];
        if (settings.depends_on?.length !== 1 || !parent?.startsWith('source:') || !sources[parent.slice(7)]?.outlook) {
          throw new Error(`${name}: Connect one Outlook Mail source.`);
        }
        const normalize = value => value.trim().replace(/\s+/g, ' ').toLowerCase();
        const headers = settings.required_headers.map(normalize);
        if (!headers.length || headers.includes('') || new Set(headers).size !== headers.length) {
          throw new Error(`${name}: Enter one or more unique required headers, one per line.`);
        }
        const rangeError = headerRangeError(settings);
        if (rangeError) throw new Error(`${name}: ${rangeError}`);
        if (settings.occurrence != null && (!Number.isSafeInteger(settings.occurrence) || settings.occurrence < 1)) {
          throw new Error(`${name}: Enter a whole number starting at 1 for occurrence.`);
        }
        if (settings.mappings) {
          const names = settings.mappings.map(column => normalize(column.output || column.source));
          if (!names.length || settings.mappings.some(column => !column.source.trim()) ||
              names.includes('') || new Set(names).size !== names.length) {
            throw new Error(`${name}: Provide a source header and a unique output name for each column.`);
          }
        }
      }
      if (settings.type === 'json_table') {
        if (settings.depends_on?.length !== 1 || !settings.depends_on[0].startsWith('source:')) throw new Error(name + ' needs one JSON source.');
        if (settings.expand?.length && !settings.fields) throw new Error(name + ' needs explicit fields when expanding an array.');
      }
      if (tableSteps.includes(settings.type) || addon) {
        if (settings.target_table != null || imports.includes(settings.type)) {
          try {
            parseSetting('target_table', settings.target_table);
          } catch (error) {
            throw new Error(`${name}: ${error.message}`);
          }
          const key = settings.target_table.toLowerCase();
          if (destinations.has(key)) {
            throw new Error(`${name}: Destination table ${settings.target_table} is already used by ${destinations.get(key)}.`);
          }
          destinations.set(key, name);
        }
      }
      if (settings.type !== 'excel_table' || settings.table_name != null) continue;
      if (settings.individual_values != null) {
        const error = individualValuesError(settings.individual_values);
        if (error) throw new Error(`${name}: ${error}`);
        continue;
      }
      if (settings.column_pattern != null) {
        const error = columnPatternError(settings.column_pattern);
        if (error) throw new Error(`${name}: ${error}`);
      }
      const mode = stopBodyMode(settings);
      if (mode === 'default') continue;
      if (!settings[mode].trim()) {
        throw new Error(`${name}: Enter a value for ${FIELD_LABELS[mode]}.`);
      }
      if (!settings.marker_header?.trim()) {
        throw new Error(`${name}: Choose a header in ${FIELD_LABELS.marker_header}.`);
      }
    }
    return {
      configuration: model.config,
      layout: model.layout,
      sql: model.sql,
      revision: model.revision,
    };
  }

  async function saveReport() {
    const saved = await api(reportUrl(model.reportId, model.reportLocation), 'PUT', draft());
    model.revision = saved.revision;
    refreshCheckInputs(saved);
    model.reportPath = saved.path || model.reportPath;
    const listed = model.workspace?.reports.find((report) => report.id === model.reportId
      && (report.location || 'local') === model.reportLocation);
    if (listed) {
      listed.period_type = saved.configuration.period_type || 'monthly';
      listed.variants = saved.configuration.variants || [];
      listed.has_shared_assets = sharedNodes().length > 0;
    }
    model.conflict = false;
    model.dirty = false;
  }

  function clearRemovedMarker(settings, previousNames, nextNames) {
    if (!settings.marker_header) return;
    const marker = normalizeExcelHeader(settings.marker_header);
    // Preserve authored references that the reader may normalize differently.
    if (previousNames.map(normalizeExcelHeader).includes(marker)
      && !nextNames.map(normalizeExcelHeader).includes(marker)) {
      delete settings.marker_header;
    }
  }

  function switchExcelSelection(node, mode) {
    if (!EXCEL_SELECTORS.includes(mode)) {
      throw new Error('Choose a workbook extraction method.');
    }
    const settings = node.settings;
    const previous = excelSelectionMode(settings);
    if (mode === previous) return;
    const inactive = extractionDrafts.get(settings) || {};
    const columnsDraftKey = `${node.id}:columns`;
    const blankRowsDraftKey = `${node.id}:blank_rows`;
    if (settings[previous] !== undefined) inactive[previous] = settings[previous];
    if (previous === 'columns') {
      inactive.require_consecutive_columns = settings.require_consecutive_columns;
      delete settings.require_consecutive_columns;
      inactive.columnsDraft = model.invalidValues[columnsDraftKey];
      delete model.invalidValues[columnsDraftKey];
    }
    for (const selector of EXCEL_SELECTORS) delete settings[selector];

    const typeKey = `${node.id}:column_types`;
    if (mode === 'individual_values') {
      inactive.tableMode = previous;
      inactive.tableTypes = settings.column_types;
      inactive.typeDraft = model.invalidValues[typeKey];
      delete settings.column_types;
      delete model.invalidValues[typeKey];
    } else if (previous === 'individual_values') {
      if (inactive.tableTypes != null) settings.column_types = inactive.tableTypes;
      if (inactive.typeDraft !== undefined) model.invalidValues[typeKey] = inactive.typeDraft;
    }

    const discoveryKeys = ['stop_at', 'stop_before', 'marker_header', 'within', 'occurrence'];
    const usesHeaders = key => key === 'columns' || key === 'column_pattern';
    if (!usesHeaders(mode)) {
      settings[mode] = inactive[mode] ?? (mode === 'individual_values'
        ? [{ anchor: '' }] : '');
    }
    if (usesHeaders(previous) && !usesHeaders(mode)) {
      inactive.headerMode = previous;
      for (const key of discoveryKeys) {
        inactive[key] = settings[key];
        delete settings[key];
        inactive[key + 'Draft'] = model.invalidValues[`${node.id}:${key}`];
        delete model.invalidValues[`${node.id}:${key}`];
      }
      if (settings.blank_rows != null) inactive.blank_rows = settings.blank_rows;
      if (inactive.stop_at == null && inactive.stop_before == null) {
        inactive.blankRowsDraft = model.invalidValues[blankRowsDraftKey];
      }
      delete settings.blank_rows;
      delete model.invalidValues[blankRowsDraftKey];
    } else if (usesHeaders(mode)) {
      if (mode === 'columns') {
        settings.columns = inactive.columns ?? [];
        if (inactive.require_consecutive_columns != null) {
          settings.require_consecutive_columns = inactive.require_consecutive_columns;
        }
        if (inactive.columnsDraft !== undefined) model.invalidValues[columnsDraftKey] = inactive.columnsDraft;
      } else {
        settings.column_pattern = inactive.column_pattern ?? excelOutputColumns('columns', inactive.columns)
          .map((name) => ({ type: 'header', name }));
      }
      if (!usesHeaders(previous)) {
        for (const key of discoveryKeys) {
          if (inactive[key] != null) settings[key] = inactive[key];
          if (inactive[key + 'Draft'] !== undefined) model.invalidValues[`${node.id}:${key}`] = inactive[key + 'Draft'];
        }
        if (stopBodyMode(settings) === 'default') {
          if (inactive.blank_rows != null) settings.blank_rows = inactive.blank_rows;
          if (inactive.blankRowsDraft !== undefined) model.invalidValues[blankRowsDraftKey] = inactive.blankRowsDraft;
        }
      }
      if (Array.isArray(settings[mode])) {
        const oldMode = usesHeaders(previous) ? previous : inactive.headerMode;
        clearRemovedMarker(settings, excelOutputColumns(oldMode, inactive[oldMode]), excelOutputColumns(mode, settings[mode]));
      }
    }
    extractionDrafts.set(settings, inactive);
    delete model.invalidValues[`${node.id}:table_name`];
  }

  function sharedNodes() {
    return model.config ? nodesFor(model.config).filter(node => node.settings.scope === 'shared') : [];
  }

  function updateField(node, key, text) {
    if (key === 'scope') {
      if (!changeScope(model.config, node.id, text)) return false;
      changed();
      clearSelection();
      model.refreshShared = false;
      notify();
      return true;
    }
    const draftKey = `${node.id}:${key}`;
    const [group, field] = key.split('.');
    if (['outlook', 'attachment'].includes(group) && node.settings[group] && field) {
      if (group === 'attachment' && field === 'mail') clearSelection();
      const settings = node.settings[group];
      const value = ['subject', 'exact_match', 'require_match', 'manual_overrides'].includes(field) ? text : String(text);
      if (['sender', 'date_from', 'date_to', 'output_filename', 'fallback_path', 'mail'].includes(field) && !value.trim()) delete settings[field];
      else if (field === 'manual_overrides' && !value.length) delete settings[field];
      else settings[field] = value;
      notify();
      changed();
      return;
    }
    const addon = addonFor(model.workspace?.addons, nodeType(node));
    if (addon) {
      const settings = node.type === 'source' ? node.settings.addon.settings : node.settings;
      const field = addon.settings.find((item) => item.key === key);
      if (!field) return;
      try {
        const value = parseAddonField(field, text);
        if (value === undefined) delete settings[key];
        else settings[key] = value;
        delete model.invalidValues[draftKey];
        notify();
      } catch (error) {
        model.invalidValues[draftKey] = text;
        notify(error.message);
      }
      changed();
      return;
    }
    try {
      const value = parseSetting(key, text);
      if (key === 'target_table') {
        const owner = destinationOwner(node.id, value);
        if (owner) throw new Error(`${value} is already used by ${owner}.`);
      }
      if (node.settings.api && ['url', 'params'].includes(key)) {
        if (key === 'params' && !Object.keys(value).length) delete node.settings.api.params;
        else node.settings.api[key] = value;
      } else if (key === 'source') {
        if (value) {
          const parent = value.startsWith('step:') ? value.slice(5) : 'source:' + value;
          connect(model.config, parent, node.id, model.workspace.node_types);
        } else {
          delete node.settings.source;
          delete node.settings.depends_on;
        }
        clearSelection();
      } else if (node.type === 'json_table' && (
        (key === 'records_path' && !value.trim()) ||
        (['expand', 'fields'].includes(key) && !Object.keys(value).length) ||
        (key === 'row_limit' && value == null)
      )) {
        delete node.settings[key];
      } else if (value == null && (node.type === 'email_table' || key === 'within' || key === 'occurrence')) {
        delete node.settings[key];
      } else if (key === 'extraction_mode') {
        switchExcelSelection(node, value);
      } else if (key === 'extract_kind') {
        const tableMode = extractionDrafts.get(node.settings)?.tableMode ?? 'columns';
        if (value === 'individual_values' || node.settings.individual_values) {
          switchExcelSelection(node, value === 'table' ? tableMode : 'individual_values');
        }
      } else if (key === 'stop_body') {
        const settings = node.settings;
        const previousMode = stopBodyMode(settings);
        const inactive = extractionDrafts.get(settings) || {};
        const marker = settings[previousMode] ?? '';
        if (previousMode === 'default' && value !== 'default') {
          if (settings.blank_rows != null) inactive.blank_rows = settings.blank_rows;
          inactive.blankRowsDraft = model.invalidValues[`${node.id}:blank_rows`];
          delete settings.blank_rows;
          delete model.invalidValues[`${node.id}:blank_rows`];
        }
        delete settings.stop_before;
        delete settings.stop_at;
        if (value === 'default') {
          delete settings.marker_header;
          if (inactive.blank_rows != null) settings.blank_rows = inactive.blank_rows;
          if (inactive.blankRowsDraft !== undefined) {
            model.invalidValues[`${node.id}:blank_rows`] = inactive.blankRowsDraft;
          }
        } else settings[value] = marker;
        extractionDrafts.set(settings, inactive);
      } else if (['marker_header', 'delivery_folder', 'publication_mode', 'missing_output', 'delivery_policy'].includes(key) && !value.trim()) {
        delete node.settings[key];
      } else {
        if (key === 'columns' && node.settings.columns?.includes(node.settings.marker_header)
          && !value.includes(node.settings.marker_header)) {
          delete node.settings.marker_header;
        }
        if (key === 'column_pattern') {
          clearRemovedMarker(node.settings, excelOutputColumns(key, node.settings[key]), excelOutputColumns(key, value));
        }
        node.settings[key] = value;
      }
      if (node.type === 'source' && key === 'filename_mode') {
        if (value === 'original') delete node.settings.output_filename;
        else node.settings.output_filename ??= `${node.name}.${node.settings.path.split(".").pop().toLowerCase()}`;
      }
      if (node.type === 'source' && key === 'output_filename') node.settings.filename_mode = 'custom';
      delete model.invalidValues[draftKey];
      if (key === 'target_table') reconcileDestinationDrafts();
      notify();
    } catch (error) {
      model.invalidValues[draftKey] = text;
      notify(`Check ${FIELD_LABELS[key]}: ${error.message}`);
    }
    changed();
  }

  function changeConnection(source, target, enabled = true) {
    try {
      if (enabled) connect(model.config, source, target, model.workspace.node_types);
      else disconnect(model.config, source, target);
      clearSelection();
      notify();
      changed();
      return true;
    } catch (error) {
      notify(error.message);
      return false;
    }
  }

  function addNode(name, type) {
    clearSelection();
    const config = model.config;
    // Capture any still-automatic positions in an older manual layout before
    // the new node changes the column depths and row counts.
    const manual = Object.keys(model.layout).length > 0;
    if (manual) model.layout = layoutFor(config, model.layout);
    const firstInput = type === 'dbt_table'
      ? Object.entries(config.steps).find(([, step]) => imports.includes(step.type) && step.target_table)
      : null;
    const addon = addonFor(model.workspace?.addons, type);
    if (addon?.kind === 'source' || ['source', API_CHOICE, OUTLOOK_CHOICE, ATTACHMENT_CHOICE].includes(type)) {
      config.sources ||= {};
      if (addon?.kind === 'source') {
        config.sources[name] = { addon: { id: type, settings: addonDefaults(addon) } };
      } else if (type === API_CHOICE) {
        config.sources[name] = { api: { url: '' } };
      } else if (type === OUTLOOK_CHOICE) {
        config.sources[name] = { outlook: { folder: 'Inbox', subject: [''], exact_match: true } };
      } else if (type === ATTACHMENT_CHOICE) {
        config.sources[name] = { attachment: { filename: '' } };
      } else {
        config.sources[name] = { path: 'source.xlsx', filename_mode: 'original' };
      }
      model.selected = `source:${name}`;
    } else {
      const mail = Object.keys(config.sources || {}).filter(key => config.sources[key].outlook);
      const json = type === 'json_table' ? nodesFor(config).filter(parent => parent.type === 'source' &&
        compatible(parent, { type, settings: {} }, model.workspace.node_types)) : [];
      const settings = {
        json_table: { depends_on: json.length === 1 ? [json[0].id] : [], target_table: 'inputs.' + name },
        email_table: {
          depends_on: mail.length === 1 ? ['source:' + mail[0]] : [],
          required_headers: [], target_table: `inputs.${name}`,
        },
        excel_table: {
          source: Object.entries(config.sources || {}).find(([, source]) => isWorkbookSource(source, model.workspace.node_types))?.[0] || '',
          sheet: 'Sheet1', columns: [], target_table: `inputs.${name}`,
        },
        dbt_table: { depends_on: firstInput ? [firstInput[0]] : [], dbt_model: name, target_table: `processed.${name}` },
        excel_report: {
          depends_on: [], template_path: 'template.xlsx', output_filename: `${name}.xlsx`,
        },
      }[type];
      config.steps[name] = { type, ...(addon ? addonDefaults(addon) : settings) };
      if (type === 'dbt_table') {
        model.sql[name] = `select *\nfrom ${firstInput?.[1].target_table || 'inputs.data'}\n`;
      }
      model.selected = name;
    }
    if (manual) model.layout = layoutFor(config, model.layout);
    changed();
  }

  function startRun(assetId, refreshMail = false, selection = null, checkName = null) {
    if (selection && (!selection.length || activeRun())) return;
    const { reportId, month, reportLocation, variantScope } = model;
    const allVariants = model.config.variants?.length && !variantScope;
    const shared = new Set(sharedNodes().map(node => node.id));
    const sharedOnly = assetId ? shared.has(assetId) : selection?.every(id => shared.has(id));
    const refresh = model.refreshShared && shared.size && !assetId && !selection ? {refresh_shared: true} : {};
    if ((assetId || selection) && allVariants && !sharedOnly) {
      notify('Choose a variant before running individual assets.', 'info');
      return;
    }
    return perform(async () => {
      if (model.dirty) await saveReport();
      if (selection) {
        const ids = new Set(nodesFor(model.config).map(node => node.id));
        if (selection !== model.selectedAssetIds || selection.some(id => !ids.has(id))) {
          throw new Error('The workflow changed. Review your selection and try again.');
        }
      }
      if (allVariants && !sharedOnly) {
        const scope = JSON.stringify([reportId, reportLocation, month, model.revision, refresh]);
        if (pendingVariantBatch?.scope !== scope) {
          pendingVariantBatch = { scope, requestId: crypto.randomUUID() };
        }
        const batch = await api('/api/run-batches', 'POST', {
          request_id: pendingVariantBatch.requestId, month,
          reports: [{ report_id: reportId, location: reportLocation, ...refresh }],
        });
        pendingVariantBatch = undefined;
        model.refreshShared = false;
        return batch;
      }
      let run;
      try {
        run = await api(selection ? '/api/runs/selection' : '/api/runs', 'POST', {
          ...(selection ? { mode: 'selected', asset_ids: selection } : {}),
          report_id: reportId, month, location: reportLocation, revision: model.revision,
          ...(assetId ? { asset_id: assetId } : {}),
          ...(checkName ? { check_name: checkName } : {}),
          ...(refreshMail ? { refresh_mail: true } : {}),
          ...refresh,
          ...(variantScope && !sharedOnly ? { variant: variantScope } : {}),
        });
      } catch (error) {
        if (selection && error.code === 'upstream_rebuild_required') {
          model.missingAssetIds = error.assetIds || [];
        }
        if (error.status === 503 || (selection && !error.status)) await refreshRuns().catch(() => {});
        throw error;
      }
      if (!assetId && !selection) model.refreshShared = false;
      if (selection) clearSelection();
      model.runs.unshift({ ...run, nodes: {}, logs: [] });
      model.selectedRun = run.id;
      model.historyOutputs = [];
      model.activityOpen = true;
      if (checkName) toast(`Checking ${assetId} · ${checkName}`);
      else if (selection) toast('Selected assets started. Follow their progress below.');
      else toast(assetId ? `${assetId} started. Follow its progress below.` : 'Report started. Follow its progress below.');
    });
  }

  async function browseVariant(variant) {
    if (model.browseVariant === variant) return;
    model.browseVariant = variant;
    model.selectedRun = null;
    model.outputs = [];
    model.historyOutputs = [];
    try { await refreshRuns(); } catch (error) { notify(error.message, 'error', error.issues); }
  }

  function updateVariants(variants) {
    if (variants.length < 2 && sharedNodes().length) {
      if (!window.confirm('Fewer than two variants will remain. Remove sharing from ' + sharedNodes().length + ' assets and rebuild them on the next run?')) return;
      for (const node of sharedNodes()) delete node.settings.scope;
      model.refreshShared = false;
    }
    clearSelection();
    if (variants.length) model.config.variants = variants;
    else delete model.config.variants;
    if (!variants.includes(model.variantScope)) model.variantScope = null;
    changed();
    notify();
    if (!variants.includes(model.browseVariant)) return browseVariant(variants[0] || null);
  }

  return {
    state: model,
    notify,
    toast,
    changed,
    updateField,
    changeConnection,
    get nodes() { return model.config ? nodesFor(model.config) : []; },
    get edges() { return model.config ? edgesFor(model.config) : []; },
    get currentRun() { return currentRun(); },
    get hasShared() { return model.config?.variants?.length >= 2 && sharedNodes().length > 0; },
    get sharedSelection() {
      const shared = new Set(sharedNodes().map(node => node.id));
      return model.selectedAssetIds.length > 0 && model.selectedAssetIds.every(id => shared.has(id));
    },
    get nodeStatuses() {
      const run = currentRun();
      const result = { ...(run?.asset_nodes || run?.nodes) };
      for (const node of sharedNodes()) {
        const latest = model.runs.find(item => item.report_id === model.reportId && item.month === model.month
          && (item.report_location || 'local') === model.reportLocation && (item.asset_nodes || item.nodes)?.[node.id]);
        if (latest) result[node.id] = (latest.asset_nodes || latest.nodes)[node.id];
        if (run?.reused_shared?.includes(node.id) && result[node.id] === 'SUCCESS' && latest === run) result[node.id] = 'REUSED';
      }
      return result;
    },
    get checkResults() {
      const results = {};
      if (!this.state.config?.checks) return results;
      const changed = new Set();
      const edges = edgesFor(model.config);
      const markChanged = id => {
        if (changed.has(id)) return;
        changed.add(id);
        for (const edge of edges) if (edge.source === id) markChanged(edge.target);
      };
      for (const run of model.runs) {
        if (run.report_id !== model.reportId || run.month !== model.month ||
            (run.report_location || 'local') !== model.reportLocation) continue;
        const sameVariant = (run.variant || null) === model.browseVariant;
        for (const [key, item] of Object.entries(run.checks || {})) {
          if (!sameVariant && model.config.steps[item.target]?.scope !== 'shared') continue;
          const rule = model.config?.checks?.[item.target]?.[item.name];
          if (!rule || results[key]) continue;
          const stale = model.dirty || model.revision !== run.source_revision ||
            [item.target, ...(model.inferredCheckInputs[key] || [])]
              .some(id => changed.has(id));
          results[key] = stale ? { ...item, status: 'STALE', count: null } : item;
        }
        for (const id of Object.keys(run.nodes || {})) {
          if (sameVariant || run.shared_assets?.includes(id)) markChanged(id);
        }
      }
      return results;
    },
    get tableSchemas() {
      const schemas = Object.create(null);
      for (const run of model.runs) {
        if (run.report_id !== model.reportId || run.month !== model.month
          || (run.report_location || 'local') !== model.reportLocation) continue;
        for (const [name, schema] of Object.entries(run.table_schemas || {})) {
          if ((run.variant || null) !== model.browseVariant && model.config?.steps?.[name]?.scope !== 'shared') continue;
          if (run.nodes?.[name] === 'SUCCESS') schemas[name] ??= schema;
        }
      }
      return schemas;
    },
    get activeRun() { return activeRun(); },
    get busy() { return model.working || Boolean(activeRun()); },
    get displayRun() {
      return model.runs.find((run) => run.id === model.selectedRun) || currentRun();
    },
    get activityFiles() {
      if (model.selectedRun) return model.historyOutputs;
      const run = this.displayRun;
      return run?.report_id === model.reportId && run?.month === model.month
        && (run?.report_location || 'local') === model.reportLocation
        && (run.variant || null) === model.browseVariant
        ? model.outputs : model.historyOutputs;
    },
    async init() {
      await perform(async () => {
        await showWorkspace(await api('/api/workspace'));
      });
    },
    async selectReport(reportId, location = 'local') {
      if (model.working) return;
      const entry = model.workspace?.reports.find((item) => item.id === reportId && (item.location || 'local') === location);
      if (entry && !canOpenReport(entry)) {
        model.view = 'catalog';
        model.inspection = null;
        return perform(async () => {
          const query = new URLSearchParams({ report: reportId, location });
          const definition = await api('/api/report/definition?' + query);
          model.inspection = { ...definition, id: reportId, location };
        });
      }
      const fromWorkspace = ['catalog', 'run-history'].includes(model.view);
      if (fromWorkspace && model.config && model.reportId === reportId && model.reportLocation === location) {
        model.view = 'workflow';
        return;
      }
      if (model.dirty && !confirm('Discard your unsaved changes and switch reports?')) return;
      await perform(async () => {
        await loadReport(reportId, location);
        if (fromWorkspace) model.view = 'workflow';
      });
    },
    refreshCatalog() {
      return perform(async () => {
        model.workspace = await api('/api/workspace');
        model.inspection = null;
        if (!model.config) await refreshRuns();
      });
    },
    reload() {
      if (model.dirty && !confirm('Discard your unsaved changes and reload this report?')) return;
      return perform(() => loadReport(model.reportId, model.reportLocation));
    },
    configureExecution(settings) {
      return perform(async () => {
        model.workspace.execution_settings = await api('/api/settings/execution', 'PUT', settings);
        model.executionSettingsOpen = false;
        toast('Execution settings saved for new batches.');
      });
    },
    configureFolders(settings) {
      if (model.dirty && !confirm('Discard unsaved changes and switch report folders?')) return;
      return perform(async () => {
        await api('/api/settings', 'PUT', settings);
        const workspace = await api('/api/workspace');
        const current = workspace.reports.find((report) => report.id === model.reportId && (report.location || 'local') === model.reportLocation);
        await showWorkspace(workspace, settings.default_location === model.reportLocation ? current : null);
        model.foldersOpen = false;
        toast('Folder settings saved. New runs use the selected output layout.');
      });
    },
    createReport() {
      model.dialog = {
        action: 'create', location: model.workspace?.report_settings?.default_location || 'local',
      };
    },
    copyReport(location) {
      const target = location || (model.reportLocation === 'shared' ? 'local'
        : model.workspace?.report_settings?.default_location || 'local');
      const sameNameExists = model.workspace?.reports.some(
        (report) => report.id === model.reportId && (report.location || 'local') === target,
      );
      model.dialog = {
        action: 'copy', location: target,
        initialName: sameNameExists ? `${model.reportId}_${target === 'local' && model.reportLocation === 'shared' ? 'local' : 'copy'}` : model.reportId,
      };
    },
    rename(node) {
      const affectedReports = Object.entries(model.config.steps)
        .filter(([, step]) => step.type === 'excel_report' && step.depends_on?.includes(node.id))
        .map(([id]) => id);
      model.dialog = {
        action: 'rename', type: nodeChoice(node), nodeId: node.id, initialName: node.name,
        affectedReports, destination: node.settings.target_table,
      };
    },
    async selectMonth(month, manual = true) {
      if (!month || model.working) return;
      if (manual) selectedPeriod = month;
      model.month = month;
      clearSelection();
      model.selectedRun = null;
      try { await refreshRuns(); } catch (error) { notify(error.message, 'error', error.issues); }
    },
    browseVariant,
    selectVariant(variant) {
      model.variantScope = variant || null;
      clearSelection();
      if (variant) return browseVariant(variant);
    },
    addVariant(value) {
      const key = value.trim();
      const variants = model.config.variants || [];
      if (!/^[a-z0-9][a-z0-9_-]{0,63}$/i.test(key)) {
        model.variantError = 'Start with a letter or digit and use up to 64 letters, digits, hyphens, or underscores.';
        return false;
      }
      if (/^(con|prn|aux|nul|com[1-9]|lpt[1-9])$/i.test(key)) {
        model.variantError = 'Windows reserves that name. Choose another key.';
        return false;
      }
      if (variants.some((variant) => variant.toLowerCase() === key.toLowerCase())) {
        model.variantError = 'This variant key already exists. Keys are case-insensitive.';
        return false;
      }
      model.variantError = '';
      updateVariants([...variants, key]);
      return true;
    },
    removeVariant(key) {
      model.variantError = '';
      return updateVariants(model.config.variants.filter((variant) => variant !== key));
    },
    setPeriodType(type) {
      if (!model.config || !model.reportWritable || model.working || activeRun()) return;
      if (type === (model.config.period_type || 'monthly')
        || !PERIOD_TYPES.some(([value]) => value === type)) return;
      model.config.period_type = type;
      changed();
      return this.selectMonth(periodFor(type, selectedPeriod), false);
    },
    save() {
      return perform(async () => {
        await saveReport();
        toast(`Report saved to ${model.reportLocation === 'shared' ? 'the shared folder' : 'your local folder'}.`);
      });
    },
    run() {
      return startRun();
    },
    clearSelection,
    toggleAsset,
    addMissingAssets,
    runSelected() {
      return startRun(null, false, model.selectedAssetIds);
    },
    runCheck(assetId, name) {
      return startRun(assetId, false, null, name);
    },
    runAsset(assetId, refreshMail = false) {
      return startRun(assetId, refreshMail);
    },
    async cancelRun(launchId) {
      if (model.canceling) return;
      refreshVersion += 1;
      model.canceling = true;
      notify();
      try {
        const run = await api(`/api/runs/${encodeURIComponent(launchId)}/cancel`, 'POST');
        const index = model.runs.findIndex((entry) => entry.id === launchId);
        if (index >= 0) model.runs[index] = { ...model.runs[index], ...run };
        toast(run.status === 'CANCELING' ? 'Cancellation requested.' : 'Run status updated.');
      } catch (error) {
        notify(error.message, 'error', error.issues);
      } finally {
        model.canceling = false;
      }
    },
    async selectRun(run) {
      model.selectedRun = run.id;
      model.activityOpen = true;
      model.historyOutputs = [];
      try {
        const files = await api(outputsUrl(run.report_id, run.month, run.report_location || 'local',
          run.backend === 'dagster-api' ? run.id : undefined, run.variant));
        if (model.selectedRun === run.id) model.historyOutputs = files;
      } catch (error) { notify(error.message, 'error', error.issues); }
    },
    submitName(name, location = 'local', periodType = 'monthly') {
      const { action, type, nodeId } = model.dialog;
      if (action === 'create' && model.dirty
        && !confirm('Discard your unsaved changes and create a new report?')) return;
      if (action === 'rename') {
        const oldName = nodeId.startsWith('source:') ? nodeId.slice(7) : nodeId;
        if (name === oldName) {
          model.dialog = null;
          return;
        }
        try {
          const newId = renameNode(model.config, nodeId, name);
          for (const values of [model.layout, model.sql]) {
            if (Object.hasOwn(values, nodeId)) {
              values[newId] = values[nodeId];
              delete values[nodeId];
            }
          }
          for (const key of Object.keys(model.invalidValues)) {
            if (key.startsWith(nodeId + ':')) {
              model.invalidValues[newId + key.slice(nodeId.length)] = model.invalidValues[key];
              delete model.invalidValues[key];
            }
          }
          model.selected = newId;
          clearSelection();
          model.dialog = null;
          notify();
          changed();
        } catch (error) {
          notify(error.message);
        }
        return;
      }
      model.dialog = null;
      if (action === 'add') {
        addNode(name, type);
        return;
      }
      return perform(async () => {
        if (action === 'create') {
          await api('/api/reports/create', 'POST', { report_id: name, location, period_type: periodType });
        } else {
          await api('/api/reports', 'POST', {
            report_id: name, copy_from: model.reportId,
            copy_from_location: model.reportLocation, location, draft: draft(),
          });
        }
        await loadReport(name, location);
        if (action === 'create') {
          model.view = 'workflow';
          notify('Starter workflow created. Set your workbook path, worksheet and column headers, then the template and its connected tables before running.', 'info');
          toast('Report created. Configure its starter nodes to get started.');
        } else {
          toast('Created an independent report copy.');
        }
      });
    },
    remove(node) {
      const checks = Object.keys(model.config.checks?.[node.id] || {});
      if (!confirm(`Remove ${node.name} and its connections${checks.length ? ' and checks (' + checks.join(', ') + ')' : ''}?`)) return;
      try { removeNode(model.config, node.id, model.inferredCheckInputs); }
      catch (error) { notify(error.message); return; }
      clearSelection();
      delete model.sql[node.id];
      delete model.layout[node.id];
      for (const key of Object.keys(model.invalidValues)) {
        if (key.startsWith(node.id + ':')) delete model.invalidValues[key];
      }
      model.selected = null;
      changed();
    },
    async poll() {
      if (!model.workspace || model.polling || model.working) return;
      model.polling = true;
      try { await refreshRuns(); }
      catch {
        model.connectionWarning = 'Could not refresh run information. Showing the last known results. Workbench will keep trying.';
      }
      finally { model.polling = false; }
    },
    destroy() { clearTimeout(toastTimer); },
  };
}
