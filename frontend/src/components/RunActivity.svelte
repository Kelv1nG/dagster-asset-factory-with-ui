<script>
  import { tick } from 'svelte';
  import Icon from './Icon.svelte';
  import StatusBadge from './StatusBadge.svelte';
  import { api } from '../lib/api.js';
  let { run, files, open, ontoggle, activeRun = null, canceling = false, oncancel } = $props();
  const canCancel = $derived(activeRun?.backend === 'dagster-api' && ['QUEUED', 'RUNNING', 'CANCELING'].includes(activeRun.status));
  const tabs = [
    { id: 'run-activity', label: 'Run Activity', panel: 'run-activity-panel' },
    { id: 'diagnostics', label: 'Diagnostics', panel: 'diagnostics-panel' },
  ];
  let selectedTab = $state('run-activity');
  const awaitingLogs = $derived(['QUEUED', 'RUNNING', 'CANCELING'].includes(run?.status));
  let logElement = $state(null);
  let deliveryUpdates = $state({});
  let retrying = $state(false);
  let retryError = $state('');
  const lines = $derived((run?.logs || []).map(
    (log) => `${new Date(log.time * 1000).toLocaleTimeString()}  ${log.message}`,
  ).join('\n'));

  $effect(() => {
    // Follow new lines unless the analyst has scrolled up to inspect an error.
    const text = lines;
    const element = logElement;
    const nearBottom = !element || element.scrollHeight - element.clientHeight - element.scrollTop < 40;
    if (selectedTab === 'run-activity' && open && text && nearBottom) {
      tick().then(() => { if (logElement) logElement.scrollTop = logElement.scrollHeight; });
    }
  });

  function selectTab(id) {
    selectedTab = id;
    if (!open) ontoggle();
  }

  async function retryDelivery(assetId) {
    const launchId = run.id;
    retrying = true;
    retryError = '';
    try {
      const result = await api('/api/runs/' + encodeURIComponent(launchId)
        + '/deliveries/' + encodeURIComponent(assetId) + '/retry', 'POST');
      deliveryUpdates[launchId + '/' + assetId] = result;
    } catch (error) {
      if (run?.id === launchId) retryError = error.message;
    } finally {
      retrying = false;
    }
  }

  function onTabKeydown(event, index) {
    let next;
    switch (event.key) {
      case 'ArrowLeft': next = (index + tabs.length - 1) % tabs.length; break;
      case 'ArrowRight': next = (index + 1) % tabs.length; break;
      case 'Home': next = 0; break;
      case 'End': next = tabs.length - 1; break;
      default: return;
    }
    event.preventDefault();
    selectTab(tabs[next].id);
    event.currentTarget.parentElement.querySelectorAll('[role="tab"]')[next].focus();
  }
</script>

<section class="activity-panel">
  <div class="activity-controls">
    <div class="activity-tabs" role="tablist" aria-label="Run details">
      {#each tabs as tab, index (tab.id)}
        <button type="button" role="tab" id={'tab-' + tab.id} aria-selected={selectedTab === tab.id}
          aria-controls={tab.panel} tabindex={selectedTab === tab.id ? 0 : -1}
          onclick={() => selectTab(tab.id)} onkeydown={(event) => onTabKeydown(event, index)}>
          {tab.label}
        </button>
      {/each}
    </div>
    <StatusBadge status={run?.status} ready />
    {#if canCancel}
      <button id="cancel-run" class="button small secondary" disabled={canceling || (activeRun.status === 'CANCELING' && !activeRun.cancel_error)} onclick={() => oncancel(activeRun.id)}>
        {canceling ? 'Canceling…' : activeRun.cancel_error ? 'Retry cancel' : activeRun.status === 'CANCELING' ? 'Canceling…' : 'Cancel run'}
      </button>
    {/if}
    <button type="button" class="activity-toggle" id="toggle-activity" aria-expanded={open}
      aria-controls="run-activity-panel diagnostics-panel" onclick={ontoggle}>
      {open ? 'Hide' : 'Show'}
    </button>
  </div>
  {#if canCancel && activeRun.id !== run?.id}
    <p class="file-note">Active run: {activeRun.report_id} · {activeRun.month}{activeRun.asset_id ? ` · ${activeRun.asset_id}` : ''}</p>
  {/if}
  <div id="run-activity-panel" class="activity-content" role="tabpanel" aria-labelledby="tab-run-activity"
    hidden={!open || selectedTab !== 'run-activity'} tabindex="0">
    {#if open && run}
      <div id="run-detail" class="activity-content">
        <header class="run-detail-header">
          <strong>{run.report_id}</strong>
          {#if run.asset_id}<span>Asset: {run.asset_id}</span>{/if}
          <span>{run.month}</span><code>{run.id.slice(0, 8)}</code>
          <span>{run.report_location === 'shared' ? 'Shared report' : 'Local report'}</span>
          {#if run.duration !== undefined}<span>{run.duration}s</span>{/if}
        </header>
        {#if run.error}<p class="run-error">{run.error}</p>{/if}
        {#each run.deliveries || [] as delivery (delivery.asset_id)}
          {@const result = deliveryUpdates[run.id + '/' + delivery.asset_id] || delivery}
          <div class="file-note">
            <strong>{delivery.asset_id} · {({
              pending: 'Delivery pending', copying: 'Copying workbook', delivered: 'Delivered',
              failed: 'Report generated · Delivery failed', interrupted: 'Delivery interrupted',
            })[result.status]}</strong>
            <div class="delivery-path">{result.path}</div>
            {#if result.error}<div>{result.error}</div>{/if}
            {#if ['failed', 'interrupted'].includes(result.status)}
              <button class="button small secondary" disabled={retrying || awaitingLogs || canCancel}
                onclick={() => retryDelivery(delivery.asset_id)}>Retry delivery</button>
            {/if}
          </div>
        {/each}
        {#if retryError}<p class="file-note" role="status">{retryError}</p>{/if}
        <pre class="run-logs" id="run-logs" bind:this={logElement}>{lines || (awaitingLogs ? 'Starting report engine…' : 'No structured logs for this run.')}</pre>
        {#if files.length}
          <p class="file-note">Published files · Reruns can replace files at the same path.</p>
          <div class="download-list">
            {#each files as file (file.path)}
              {#if file.available !== false}
                <a href={file.url} download title={file.path}><Icon name="download" size={14} />{file.name}</a>
              {:else}
                <span class="file-note">{file.name} · File unavailable</span>
              {/if}
            {/each}
          </div>
        {/if}
      </div>
    {:else}
      <div class="activity-empty">
        <Icon name="play" size={22} />
        <div>
          <strong>Your workflow is ready to run</strong>
            <p>Choose a report period and run the report. Progress and errors will appear here.</p>
        </div>
      </div>
    {/if}
  </div>
  <div id="diagnostics-panel" class="activity-content" role="tabpanel" aria-labelledby="tab-diagnostics"
    hidden={!open || selectedTab !== 'diagnostics'} tabindex="0">
    {#if run?.engine_warning}<p class="run-error">{run.engine_warning} Showing the last known run information.</p>{/if}
    {#if run?.console}
      <pre class="run-logs">{run.console}</pre>
    {:else if !run?.engine_warning}
      <div class="activity-empty">
        <Icon name="terminal" size={22} />
        <div>
          <strong>No diagnostics available</strong>
          <p>Process output and engine warnings will appear here when available.</p>
        </div>
      </div>
    {/if}
  </div>
</section>

<style>
  .file-note { margin: 8px 16px; color: var(--muted); font-size: 12px; line-height: 1.5; }
  .delivery-path { overflow-wrap: anywhere; }
  .activity-controls {
    display: flex;
    flex: none;
    flex-wrap: wrap;
    align-items: center;
    padding: 6px 12px;
    gap: 6px 10px;
    border-bottom: 1px solid var(--border);
  }
  .activity-controls > #cancel-run { flex-shrink: 0; }
  .activity-panel {
    display: flex;
    flex-direction: column;
    margin-top: 22px;
    border: 1px solid var(--border);
    border-radius: 8px;
    background: var(--surface);
    overflow: hidden;
  }

  .activity-tabs {
    display: flex;
    min-width: 0;
    gap: 4px;
    margin-right: auto;
  }

  .activity-tabs button, .activity-toggle {
    padding: 7px 9px;
    border: 0;
    border-radius: 5px;
    background: none;
    color: var(--muted);
    font-size: 13px;
  }

  .activity-tabs button[aria-selected="true"] {
    color: var(--accent);
    background: var(--accent-soft);
    font-weight: 600;
  }

  .activity-tabs button:hover, .activity-toggle:hover {
    color: var(--text);
    background: var(--surface-raised);
  }

  .activity-empty {
    flex: 1;
    overflow: auto;
    display: flex;
    align-items: center;
    gap: 16px;
    padding: 23px;
    color: var(--muted);
  }

  .activity-empty strong {
    font-size: 14px;
    font-weight: 500;
  }

  .activity-empty p {
    margin: 7px 0 0;
    font-size: 13px;
    line-height: 1.6;
  }

  .run-detail-header {
    flex-shrink: 0;
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 14px;
    padding: 14px 18px;
    font-size: 12px;
    color: var(--muted);
  }

  .run-detail-header strong {
    color: var(--text);
    font-weight: 500;
  }

  .run-logs {
    margin: 0;
    flex: 1;
    min-height: 80px;
    overflow: auto;
    padding: 18px 20px;
    background: var(--log-background);
    color: var(--log-text);
    font: 12px/1.8 var(--mono);
    white-space: pre-wrap;
    overflow-wrap: anywhere;
  }

  .run-error {
    margin: 0;
    padding: 14px 18px;
    background: var(--danger-soft);
    color: var(--danger);
    font-size: 14px;
    max-height: 100px;
    overflow: auto;
    flex-shrink: 0;
  }

  .activity-content {
    display: flex;
    flex-direction: column;
    flex: 1;
    min-height: 0;
    overflow: auto;
  }

  .activity-content[hidden] { display: none; }

  .download-list {
    flex-shrink: 0;
    max-height: 100px;
    overflow: auto;
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
    padding: 14px 18px;
    border-top: 1px solid var(--border);
  }

  .download-list a {
    display: flex;
    align-items: center;
    gap: 7px;
    padding: 7px 10px;
    border: 1px solid var(--border);
    border-radius: 5px;
    background: var(--accent-soft);
    color: var(--accent);
    text-decoration: none;
    font-size: 12px;
  }
</style>
