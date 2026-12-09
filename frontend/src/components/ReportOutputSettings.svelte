<script>
  import { onMount } from 'svelte';
  import { api, title } from '../lib/api.js';

  let { storage, defaults, reportId, month, location, filename, writable, legacyPath, onapply, oncancel } = $props();
  let dialog;
  let root = $state('');
  let layout = $state('');
  let preview = $state(null);
  let error = $state('');
  let ready = $state(false);
  let pending = $state(true);
  let adoptAppSettings = $state(false);
  const needsAdoption = $derived(legacyPath && !storage && !adoptAppSettings && !root.trim() && !layout.trim());

  onMount(() => {
    root = storage?.root || '';
    layout = storage?.layout || '';
    ready = true;
    dialog.showModal();
  });

  function proposal() {
    return Object.fromEntries(Object.entries({ root: root.trim(), layout: layout.trim() })
      .filter(([, value]) => value));
  }

  $effect(() => {
    if (!ready) return;
    const settings = proposal();
    const request = {
      report_id: reportId, month, location, output_filename: filename || 'report.xlsx',
    };
    if (!legacyPath || storage || adoptAppSettings || Object.keys(settings).length) request.report_storage = settings;
    let current = true;
    pending = true;
    error = '';
    const timer = setTimeout(async () => {
      try {
        const result = await api('/api/output-preview', 'POST', request);
        if (current) preview = result;
      } catch (failure) {
        if (current) { error = failure.message; preview = null; }
      } finally {
        if (current) pending = false;
      }
    }, 150);
    return () => { current = false; clearTimeout(timer); };
  });
</script>

<dialog bind:this={dialog} oncancel={(event) => { event.preventDefault(); oncancel(); }}>
  <form onsubmit={(event) => { event.preventDefault(); if (writable && !needsAdoption && !pending && !error) onapply(proposal()); }}>
    <h2>Report output settings</h2>
    {#if !writable}<p>This shared report is read-only.</p>{/if}
    {#if legacyPath && !storage && !adoptAppSettings}
      <p>This report uses a legacy storage path. Apply an override or use app settings to run it here.</p>
    {/if}
    <label class="field">
      Output folder
      <input id="report-output-root" bind:value={root} placeholder={defaults?.output_root || defaults?.default_output_root || 'App output folder'} disabled={!writable} spellcheck="false" />
      <small>{root.trim() ? 'Report setting' : 'Using app settings'}</small>
    </label>
    <label class="field">
      Folder layout
      <input id="report-output-layout" bind:value={layout} placeholder={defaults?.output_template || '{report}/{period}/{stage}'} disabled={!writable} spellcheck="false" />
      <small>{layout.trim() ? 'Report setting' : 'Using app settings'} · Include {'{report}'}, {'{period}'}, and {'{stage}'}.</small>
    </label>
    {#if writable && (root || layout || (legacyPath && !storage && !adoptAppSettings))}
      <button type="button" class="button small secondary" onclick={() => { root = ''; layout = ''; adoptAppSettings = true; }}>Use app settings</button>
    {/if}
    <div id="report-output-preview" aria-live="polite">
      <h3>Folders for {month}</h3>
      {#if pending}
        <p>Checking paths…</p>
      {:else if error}
        <p class="notice">{error}</p>
      {:else if preview}
        <dl>
          {#each Object.entries(preview.directories || {}) as [stage, path] (stage)}
            <dt>{title(stage)}</dt><dd><code>{path}</code></dd>
          {/each}
        </dl>
      {/if}
    </div>
    <div class="actions">
      <button type="button" class="button secondary" onclick={oncancel}>{writable ? 'Cancel' : 'Close'}</button>
      {#if writable}
        <button id="apply-report-output-settings" class="button primary" type="submit" disabled={needsAdoption || pending || Boolean(error)}>Apply to draft</button>
      {/if}
    </div>
  </form>
</dialog>

<style>
  dialog { width: 560px; max-width: calc(100vw - 32px); max-height: calc(100vh - 32px); padding: 28px; border: 1px solid var(--border); border-radius: 12px; background: var(--surface); color: var(--text); }
  dialog::backdrop { background: #07101ca6; }
  h2 { margin: 0 0 16px; font-size: 22px; }
  h3 { margin: 18px 0 8px; font-size: 14px; }
  dl { display: grid; grid-template-columns: auto minmax(0, 1fr); gap: 6px 12px; font-size: 13px; }
  dd { margin: 0; overflow-wrap: anywhere; color: var(--muted); }
  .actions { display: flex; justify-content: flex-end; gap: 8px; margin-top: 20px; }
</style>
