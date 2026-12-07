<script>
  import { onMount } from 'svelte';
  import { api, title } from '../lib/api.js';

  let { settings, busy, error, reportId, month, location, outputFilename, onsubmit, oncancel } = $props();
  let dialog;
  let sharedPath = $state('');
  let defaultLocation = $state('local');
  let outputRoot = $state('');
  let outputTemplate = $state('{report}/{period}/{stage}');
  let preview = $state('');
  let previewError = $state('');
  let previewPending = $state(true);
  let ready = $state(false);
  let previewVersion = 0;

  onMount(() => {
    sharedPath = settings?.shared_reports_path || '';
    defaultLocation = settings?.default_location || 'local';
    outputRoot = settings?.output_root || '';
    outputTemplate = settings?.output_template || '{report}/{period}/{stage}';
    ready = true;
    dialog.showModal();
  });

  function preferences() {
    return {
      shared_reports_path: sharedPath.trim() || null,
      default_location: sharedPath.trim() ? defaultLocation : 'local',
      output_root: outputRoot.trim() || null,
      output_template: outputTemplate.trim(),
    };
  }

  async function checkPreview(proposal) {
    const version = ++previewVersion;
    previewPending = true;
    previewError = '';
    try {
      const result = await api('/api/output-preview', 'POST', {
        ...proposal, report_id: reportId, month, location,
        output_filename: outputFilename || 'report.xlsx',
      });
      if (version !== previewVersion) return false;
      preview = result.report_path;
      return true;
    } catch (error) {
      if (version === previewVersion) { preview = ''; previewError = error.message; }
      return false;
    } finally {
      if (version === previewVersion) previewPending = false;
    }
  }

  $effect(() => {
    if (!ready) return;
    const proposal = preferences();
    previewVersion += 1; // A slow response must not preview an earlier edit.
    previewPending = true;
    const timer = setTimeout(() => checkPreview(proposal), 150);
    return () => { clearTimeout(timer); previewVersion += 1; };
  });

  function changePath(event) {
    const previous = sharedPath;
    sharedPath = event.currentTarget.value;
    if (!previous && sharedPath.trim()) defaultLocation = 'shared';
    if (!sharedPath.trim()) defaultLocation = 'local';
  }

  async function submit(event) {
    event.preventDefault();
    if (busy) return;
    const proposal = preferences();
    if (await checkPreview(proposal)) onsubmit(proposal);
  }
</script>

<dialog id="report-folders-dialog" bind:this={dialog} oncancel={(event) => { event.preventDefault(); if (!busy) oncancel(); }}>
  <form id="report-folders-form" onsubmit={submit}>
    <h2>Folder settings</h2>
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
    <h3>Generated files</h3>
    <label class="field">
      Output folder
      <input id="output-root" bind:value={outputRoot} disabled={busy} placeholder={settings?.default_output_root || 'Inside your sandbox: output'} spellcheck="false" />
      <small>Leave blank to use the output folder inside this sandbox.</small>
    </label>
    <label class="field">
      Folder layout
      <input id="output-template" bind:value={outputTemplate} disabled={busy} spellcheck="false" />
      <small>Use {'{report}'}, {'{period}'}, and {'{stage}'} once each, separated by slashes.</small>
    </label>
    <button id="reset-output-layout" type="button" class="button secondary" disabled={busy} onclick={() => { outputTemplate = '{report}/{period}/{stage}'; }}>Use default layout</button>
    <div class="local-path"><strong>Report output preview</strong><code id="output-path-preview">{previewPending ? 'Checking path…' : preview || 'Enter a valid folder layout.'}</code></div>
    {#if previewError}<div id="output-preview-error" class="notice" role="status">{previewError}</div>{/if}
    <p class="workspace-note">Shared reports add a shared folder inside the output folder. Existing files stay where they are. Working databases and run history stay in this sandbox.</p>
    {#if error}<div class="notice" role="status">{error}</div>{/if}
    <div class="actions">
      <button type="button" class="button secondary" disabled={busy} onclick={oncancel}>Cancel</button>
      <button id="save-folder-settings" type="submit" class="button primary" disabled={busy || previewPending || Boolean(previewError)}>{busy ? 'Saving…' : 'Save folder settings'}</button>
    </div>
  </form>
</dialog>

<style>
  dialog {
    width: 510px;
    max-width: calc(100vw - 32px);
    max-height: calc(100vh - 32px);
    overflow-y: auto;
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

  h3 { margin: 24px 0 14px; font-size: 16px; }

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
