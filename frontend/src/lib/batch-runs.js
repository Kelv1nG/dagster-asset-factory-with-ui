import { periodFor } from './periods.mjs';
import { api, outputsUrl } from './api.js';

const batchUrl = '/api/run-batches';
const batchPath = (id) => `${batchUrl}/${encodeURIComponent(id)}`;

export function createBatchRuns() {
  const state = {
    records: [],
    selectedId: null,
    selectedReports: [],
    month: periodFor('monthly'),
    review: null,
    reviewItems: [],
    working: false,
    error: '',
    childRun: null,
    childFiles: [],
    loadingRun: false,
  };
  let version = 0;
  let runVersion = 0;
  let polling = false;

  function remember(record) {
    state.records = [record, ...state.records.filter(({ id }) => id !== record.id)];
    state.selectedId = record.id;
  }

  async function update(action) {
    if (state.working) return;
    version += 1;
    state.working = true;
    state.error = '';
    try {
      const record = await action();
      remember(record);
      return record;
    } catch (error) {
      state.error = error.message;
    } finally {
      state.working = false;
    }
  }

  return {
    state,
    show(record) {
      version += 1;
      remember(record);
      this.closeRun();
    },
    get selected() {
      return state.records.find(({ id }) => id === state.selectedId) || state.records[0];
    },
    get busyBatch() { return state.records.some(({ status }) => status !== 'COMPLETE'); },
    async poll() {
      if (polling || state.working) return;
      polling = true;
      const started = version;
      try {
        const records = await api(batchUrl);
        if (started === version) state.records = records;
      } catch (error) {
        if (started === version && !state.error) state.error = error.message;
      } finally {
        polling = false;
      }
    },
    beginReview(reports = state.selectedReports, month = state.month) {
      if (!reports.length || !month || state.working) return;
      state.review = {
        request_id: crypto.randomUUID(),
        month,
        reports: reports.map(({ id, location, selectedVariants, has_shared_assets }) => ({
          ...(has_shared_assets ? { refresh_shared: false } : {}),
          report_id: id, location: location || 'local',
          ...(selectedVariants?.length ? { variants: selectedVariants } : {}),
        })),
      };
      state.reviewItems = reports.flatMap(({ id, location, variants, selectedVariants }) => {
        const keys = selectedVariants || variants;
        return (keys?.length ? keys : [null]).map((variant) => ({
          report_id: id, location: location || 'local', variant,
        }));
      });
      state.error = '';
    },
    cancelReview() {
      state.review = null;
      state.error = '';
    },
    async submit() {
      if (!state.review) return;
      const accepted = await update(() => api(batchUrl, 'POST', state.review));
      if (accepted) state.review = null;
      return accepted;
    },
    resume(record) { return update(() => api(`${batchPath(record.id)}/resume`, 'POST')); },
    async cancel(launchId) {
      if (state.working) return;
      version += 1;
      state.working = true;
      state.error = '';
      try {
        const run = await api(`/api/runs/${encodeURIComponent(launchId)}/cancel`, 'POST');
        const batch = this.selected;
        const row = batch?.items.find((item) => item.launch_id === launchId)
          || batch?.preparations?.find((prep) => prep.launch_id === launchId);
        if (row) {
          row.cancel_requested = true;
          row.cancel_error = run.cancel_error;
        }
      } catch (error) {
        state.error = error.message;
      } finally {
        state.working = false;
      }
    },
    select(id) {
      state.selectedId = id;
      state.error = '';
      this.closeRun();
    },
    closeRun() {
      runVersion += 1;
      state.childRun = null;
      state.childFiles = [];
      state.loadingRun = false;
    },
    async openRun(launchId) {
      const started = ++runVersion;
      state.error = '';
      state.loadingRun = true;
      state.childRun = null;
      state.childFiles = [];
      try {
        const run = await api(`/api/runs/${encodeURIComponent(launchId)}`);
        const files = await api(outputsUrl(run.report_id, run.month, run.report_location || 'local',
          run.backend === 'dagster-api' ? run.id : undefined, run.variant));
        if (started === runVersion) {
          state.childRun = run;
          state.childFiles = files;
        }
      } catch (error) {
        if (started === runVersion) state.error = error.message;
      } finally {
        if (started === runVersion) state.loadingRun = false;
      }
    },
  };
}
