<script>
  import { onMount } from 'svelte';
  import { title } from '../lib/api.js';

  let { settings, busy, error, onsubmit, oncancel } = $props();
  let dialog;
  let sharedPath = $state('');
  let defaultLocation = $state('local');

  onMount(() => {
    sharedPath = settings?.shared_reports_path || '';
    defaultLocation = settings?.default_location || 'local';
    dialog.showModal();
  });

  function changePath(event) {
    const previous = sharedPath;
    sharedPath = event.currentTarget.value;
    if (!previous && sharedPath.trim()) defaultLocation = 'shared';
    if (!sharedPath.trim()) defaultLocation = 'local';
  }

  function submit(event) {
    event.preventDefault();
    onsubmit({
      shared_reports_path: sharedPath.trim() || null,
      default_location: sharedPath.trim() ? defaultLocation : 'local',
    });
  }
</script>

<dialog id="report-folders-dialog" bind:this={dialog} oncancel={(event) => { event.preventDefault(); if (!busy) oncancel(); }}>
  <form id="report-folders-form" onsubmit={submit}>
    <h2>Report folders</h2>
    <p>Choose where report configurations, SQL, and templates are saved.</p>
    <label class="field">
      Shared reports folder
      <input
        id="shared-reports-path"
        value={sharedPath}
        disabled={busy}
        placeholder="\\server\TeamReports"
        spellcheck="false"
        oninput={changePath}
      />
      <small>Use an existing folder accessible from this computer. Leave blank to work locally.</small>
    </label>
    <label class="field">
      Open reports from by default
      <select id="default-report-location" bind:value={defaultLocation} disabled={busy}>
        {#each ['shared', 'local'] as location}
          <option value={location} disabled={location === 'shared' && !sharedPath.trim()}>{title(location)}</option>
        {/each}
      </select>
    </label>
    <div class="local-path"><strong>Local reports folder</strong><code>{settings?.local_reports_path || 'Inside your sandbox'}</code></div>
    <p class="workspace-note">Working databases, outputs, and run history stay in your local sandbox. Saving a shared report updates the shared copy directly.</p>
    {#if error}<div class="notice" role="status">{error}</div>{/if}
    <div class="actions">
      <button type="button" class="button secondary" disabled={busy} onclick={oncancel}>Cancel</button>
      <button type="submit" class="button primary" disabled={busy}>{busy ? 'Saving…' : 'Save folder settings'}</button>
    </div>
  </form>
</dialog>

<style>
  dialog {
    width: 510px;
    max-width: calc(100vw - 32px);
    padding: 28px;
    border: 1px solid var(--border);
    border-radius: 12px;
    color: var(--text);
    background: var(--surface);
    box-shadow: var(--shadow);
  }
  dialog::backdrop {
    background: #07101ca6;
    backdrop-filter: blur(3px);
  }

  h2 {
    margin: 0 0 10px;
    font-size: 22px;
  }

  p {
    color: var(--muted);
    font-size: 14px;
    line-height: 1.6;
    margin: 0 0 22px;
  }

  .local-path {
    margin: 20px 0;
    font-size: 13px;
  }

  .local-path strong {
    display: block;
    margin-bottom: 8px;
    font-weight: 500;
  }

  code {
    display: block;
    color: var(--muted);
    overflow-wrap: anywhere;
  }

  .workspace-note {
    padding: 12px;
    background: var(--surface-raised);
    border-radius: 6px;
    font-size: 12px;
  }

  .actions {
    display: flex;
    justify-content: flex-end;
    gap: 9px;
    margin-top: 24px;
  }
</style>
