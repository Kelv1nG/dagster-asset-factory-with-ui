<script>
  import { onMount } from 'svelte';
  import Icon from './Icon.svelte';
  import { title } from '../lib/api.js';

  let { reports, selected, month, working, dirtyReport, busyBatch, onselect, onperiod, onopen, oncreate, onreview } = $props();
  let heading;
  let search = $state('');
  let locationFilter = $state('all');

  const query = $derived(search.trim().toLowerCase());
  const visible = $derived(reports.filter(({ id, location = 'local' }) =>
    (locationFilter === 'all' || location === locationFilter)
    && (id.toLowerCase().includes(query) || title(id).toLowerCase().includes(query))));
  const selectedKeys = $derived(new Set(selected.map(reportKey)));
  const dirtySelected = $derived(dirtyReport && selectedKeys.has(reportKey(dirtyReport)));
  const unselectedVisible = $derived(visible.filter((report) => !selectedKeys.has(reportKey(report))));

  onMount(() => { heading.focus({ preventScroll: true }); });

  function reportKey({ id, location = 'local' }) {
    return `${location}/${id}`;
  }

  function removeReport(report) {
    const key = reportKey(report);
    onselect(selected.filter((entry) => reportKey(entry) !== key));
  }

  function changePeriod(event) {
    const input = event.currentTarget;
    if (input.value && input.validity.valid) onperiod(input.value);
    else input.value = month;
  }
</script>

<section id="reports-view" aria-labelledby="reports-heading">
  <header class="heading">
    <h1 id="reports-heading" bind:this={heading} tabindex="-1">Reports</h1>
    <button id="create-report-from-catalog" class="button secondary" type="button" disabled={working} onclick={oncreate}>
      <Icon name="plus" size={16} />Create report
    </button>
  </header>

  <div class="section-card">
    <div class="filters">
      <label class="field" for="report-search">
        Search reports
        <input id="report-search" type="search" placeholder="Report name or ID" bind:value={search} />
      </label>
      <label class="field" for="report-location-filter">
        Location
        <select id="report-location-filter" value={locationFilter} onchange={(event) => { locationFilter = event.currentTarget.value; }}>
          <option value="all">All locations</option>
          <option value="local">Local</option>
          <option value="shared">Shared</option>
        </select>
      </label>
    </div>

    <div class="batch-toolbar">
      <div class="selection-controls">
        <strong id="report-selection-count" aria-live="polite" aria-atomic="true">{selected.length} selected</strong>
        <button id="select-visible-reports" class="button small secondary" type="button" disabled={!unselectedVisible.length}
          onclick={() => onselect([...selected, ...unselectedVisible])}>Select visible</button>
        {#if selected.length}
          <button class="link-button" type="button" onclick={() => onselect([])}>Clear selection</button>
        {/if}
      </div>
      <div class="batch-controls">
        <label class="field" for="batch-period">
          Report period
          <input id="batch-period" type="month" min="2026-10" value={month} disabled={working} onchange={changePeriod} />
        </label>
        <button id="review-batch" class="button primary" type="button"
          disabled={!selected.length || !month || working || dirtySelected || busyBatch}
          aria-describedby={dirtySelected ? 'batch-dirty-report' : busyBatch ? 'batch-already-active' : undefined}
          onclick={onreview}>Review {selected.length} {selected.length === 1 ? 'report' : 'reports'}</button>
      </div>
    </div>

    {#if dirtySelected}
      <div class="selection-notice" role="status">
        <span id="batch-dirty-report">{title(dirtyReport.id)} ({title(dirtyReport.location || 'local')}) has unsaved changes. Save the report or remove it from the selection before review.</span>
        <button id="remove-unsaved-report" class="link-button" type="button" onclick={() => removeReport(dirtyReport)}>Remove from selection</button>
      </div>
    {:else if busyBatch}
      <p class="selection-notice" id="batch-already-active" role="status">An unfinished batch is available in Run history.</p>
    {/if}

    {#if visible.length}
      <ul class="report-results" aria-label="Matching reports">
        {#each visible as report (reportKey(report))}
          {@const location = report.location || 'local'}
          {@const label = title(report.id)}
          {@const checked = selectedKeys.has(reportKey(report))}
          <li class:checked>
            <div class="report-checkbox">
              <input type="checkbox" {checked} data-report-select={report.id} data-location={location}
                aria-label={`Select ${label} (${title(location)})`}
                onchange={(event) => event.currentTarget.checked ? onselect([...selected, report]) : removeReport(report)} />
            </div>
            <div class="report-identity">
              <button type="button" class="report-name" data-open-report={report.id} data-location={location}
                aria-label={`Open ${label} (${title(location)})`} disabled={working} onclick={() => onopen(report.id, location)}>{label}</button>
              <code>{report.id}</code>
            </div>
            <span class="count-tag report-location">{title(location)}</span>
            <span class="report-steps">{report.steps} {report.steps === 1 ? 'step' : 'steps'}</span>
          </li>
        {/each}
      </ul>
    {:else}
      <p class="empty-results" role="status">{reports.length ? 'No reports match your search or location.' : 'No reports in this workspace yet.'}</p>
    {/if}
  </div>
</section>

<style>
  .heading {
    display: flex;
    align-items: center;
    justify-content: space-between;
    flex-wrap: wrap;
    gap: 12px;
    padding: 30px 0 24px;
  }

  h1 {
    margin: 0;
    font-size: 30px;
    font-weight: 650;
    letter-spacing: -.8px;
  }

  .filters {
    display: grid;
    grid-template-columns: minmax(0, 28rem) minmax(0, 11rem);
    gap: 14px;
    padding: 20px;
  }

  .field { margin: 0; }

  .batch-toolbar, .selection-controls, .batch-controls {
    display: flex;
    align-items: flex-end;
    flex-wrap: wrap;
    gap: 12px;
  }

  .batch-toolbar {
    justify-content: space-between;
    padding: 15px 20px;
    border-block: 1px solid var(--border);
    background: var(--surface-raised);
  }

  .selection-controls { align-items: center; }
  .selection-controls strong { font-size: 14px; font-weight: 650; }
  .batch-controls input { min-width: 10rem; }

  .selection-notice {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: 8px 14px;
    margin: 0;
    padding: 13px 20px;
    border-bottom: 1px solid var(--border);
    background: var(--warning-soft);
    color: var(--warning);
    font-size: 13px;
    line-height: 1.5;
    overflow-wrap: anywhere;
  }

  .selection-notice button { color: inherit; }

  .report-results { list-style: none; margin: 0; padding: 0; }

  .report-results li {
    display: grid;
    grid-template-columns: auto minmax(0, 1fr) minmax(4rem, .2fr) minmax(4rem, .2fr);
    align-items: center;
    gap: 14px;
    padding: 14px 20px;
  }

  .report-results li + li { border-top: 1px solid var(--border); }
  .report-results li.checked { background: var(--accent-soft); }

  .report-checkbox input {
    display: block;
    width: 18px;
    height: 18px;
    margin: 0;
    cursor: pointer;
  }

  .report-checkbox input:focus-visible { outline: 3px solid var(--accent); outline-offset: 3px; }
  .report-identity { min-width: 0; }

  .report-name {
    max-width: 100%;
    padding: 2px 0;
    border: 0;
    background: none;
    color: var(--accent);
    font-size: 15px;
    font-weight: 600;
    text-align: left;
    overflow-wrap: anywhere;
  }

  .report-name:hover:not(:disabled) { text-decoration: underline; }

  .report-identity code, .report-steps {
    display: block;
    color: var(--muted);
    font-size: 12px;
    overflow-wrap: anywhere;
  }

  .report-identity code { margin-top: 3px; }
  .report-location { justify-self: start; }

  .empty-results {
    margin: 0;
    padding: 28px 20px;
    color: var(--muted);
    font-size: 14px;
  }

  @media (max-width: 620px) {
    .heading { padding-top: 24px; }

    .filters, .batch-toolbar, .selection-notice, .report-results li { padding-inline: 14px; }
    .filters { grid-template-columns: minmax(0, 1fr); }

    .report-results li {
      grid-template-columns: auto auto minmax(0, 1fr);
      gap: 6px 12px;
    }

    .report-checkbox { grid-row: 1 / span 2; }
    .report-identity { grid-column: 2 / -1; }
    .report-location { grid-column: 2; }
  }
</style>
