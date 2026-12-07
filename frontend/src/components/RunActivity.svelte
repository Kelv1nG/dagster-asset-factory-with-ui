<script>
  import { tick } from 'svelte';
  import Icon from './Icon.svelte';
  import StatusBadge from './StatusBadge.svelte';
  let { run, files, open, ontoggle, activeRun = null, canceling = false, oncancel } = $props();
  const canCancel = $derived(activeRun?.backend === 'dagster-api' && ['QUEUED', 'RUNNING', 'CANCELING'].includes(activeRun.status));
  let logElement = $state(null);
  const lines = $derived((run?.logs || []).map(
    (log) => `${new Date(log.time * 1000).toLocaleTimeString()}  ${log.message}`,
  ).join('\n'));

  $effect(() => {
    // Follow new lines unless the analyst has scrolled up to inspect an error.
    const text = lines;
    const element = logElement;
    const nearBottom = !element || element.scrollHeight - element.clientHeight - element.scrollTop < 40;
    if (text && nearBottom) tick().then(() => { if (logElement) logElement.scrollTop = logElement.scrollHeight; });
  });
</script>

<section class="activity-panel">
  <div class="activity-controls">
  <button class="activity-heading" id="toggle-activity" aria-expanded={open} onclick={ontoggle}>
    <span><Icon name="terminal" size={16} /><strong>Run activity</strong><StatusBadge status={run?.status} ready /></span>
    <span>{open ? 'Hide' : 'Show'}</span>
  </button>
  {#if canCancel}
    <button id="cancel-run" class="button small secondary" disabled={canceling || (activeRun.status === 'CANCELING' && !activeRun.cancel_error)} onclick={() => oncancel(activeRun.id)}>
      {canceling ? 'Canceling…' : activeRun.cancel_error ? 'Retry cancel' : activeRun.status === 'CANCELING' ? 'Canceling…' : 'Cancel run'}
    </button>
  {/if}
  </div>
  {#if canCancel && activeRun.id !== run?.id}
    <p class="file-note">Active run: {activeRun.report_id} · {activeRun.month}{activeRun.asset_id ? ` · ${activeRun.asset_id}` : ''}</p>
  {/if}
  {#if open}
    {#if run}
      <div id="run-detail">
        <header class="run-detail-header">
          <strong>{run.report_id}</strong>
          {#if run.asset_id}<span>Asset: {run.asset_id}</span>{/if}
          <span>{run.month}</span><code>{run.id.slice(0, 8)}</code>
          <span>{run.report_location === 'shared' ? 'Shared report' : 'Local report'}</span>
          {#if run.duration !== undefined}<span>{run.duration}s</span>{/if}
        </header>
        {#if run.error}<p class="run-error">{run.error}</p>{/if}
        {#if run.engine_warning}<p class="run-error">{run.engine_warning} Showing the last known run information.</p>{/if}
        <pre class="run-logs" id="run-logs" bind:this={logElement}>{lines || run.console || 'Starting report engine…'}</pre>
        {#if run.console && lines}
          <details><summary>Process output and diagnostics</summary><pre class="run-logs">{run.console}</pre></details>
        {/if}
        {#if files.length}
            <p class="file-note">Published files · Reruns can replace files at the same path.</p>
          <div class="download-list">
            {#each files as file (file.path)}
                {#if file.available !== false}<a href={file.url} download title={file.path}><Icon name="download" size={14} />{file.name}</a>{:else}<span class="file-note">{file.name} · File unavailable</span>{/if}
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
  {/if}
</section>

<style>
  .file-note { margin: 8px 16px; color: var(--muted); font-size: 12px; line-height: 1.5; }
  .activity-controls { display: flex; flex-wrap: wrap; align-items: center; padding-right: 12px; gap: 8px; }
  .activity-controls .activity-heading { flex: 1; min-width: 0; }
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

  .activity-heading {
    flex-shrink: 0;
    display: flex;
    align-items: center;
    justify-content: space-between;
    width: 100%;
    padding: 15px 18px;
    border: 0;
    background: none;
    color: var(--muted);
    text-align: left;
    font-size: 12px;
  }

  .activity-heading > span:first-child {
    display: flex;
    align-items: center;
    gap: 10px;
  }

  .activity-heading strong {
    font-size: 14px;
    color: var(--text);
    font-weight: 550;
  }

  .activity-empty {
    flex: 1;
    overflow: auto;
    display: flex;
    align-items: center;
    gap: 16px;
    padding: 23px;
    border-top: 1px solid var(--border);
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
    border-top: 1px solid var(--border);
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

  #run-detail {
    display: flex;
    flex-direction: column;
    flex: 1;
    min-height: 0;
    overflow: auto;
  }

  details { flex-shrink: 0; }
  details .run-logs { max-height: 200px; }

  summary {
    padding: 12px 18px;
    color: var(--muted);
    font-size: 12px;
    cursor: pointer;
  }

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
