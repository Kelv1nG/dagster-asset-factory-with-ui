<script>
  import { onMount } from 'svelte';
  import Icon from './Icon.svelte';
  import { TYPES } from '../lib/graph.mjs';
  let { request, reportId, existingNames, existingModelNames = [], reportNames = [], sharedAvailable = false, onsubmit, oncancel } = $props();
  let dialog;
  let name = $state('');
  let nameInput;
  let destination = $state('local');
  const duplicate = $derived(request.action === 'copy');
  const creating = $derived(request.action === 'create');
  const renaming = $derived(request.action === 'rename');
  const reportAction = $derived(duplicate || creating);

  onMount(() => {
    name = request.initialName || (duplicate ? `${reportId}_copy` : '');
    destination = request.location || 'local';
    dialog.showModal();
    nameInput.focus();
  });

  function submit(event) {
    event.preventDefault();
    const names = reportAction
      ? reportNames.filter((report) => (report.location || 'local') === destination).map((report) => report.id)
      : existingNames;
    if (names.some((existing) => existing.toLowerCase() === name.trim().toLowerCase())) {
      nameInput.setCustomValidity('Choose a name that is not already used.');
      nameInput.reportValidity();
      return;
    }
    if (request.action === 'add' && request.type === 'dbt_table'
      && existingModelNames.some((existing) => existing.toLowerCase() === name.trim().toLowerCase())) {
      nameInput.setCustomValidity('A SQL model already uses this name. Choose another asset name.');
      nameInput.reportValidity();
      return;
    }
    onsubmit(name.trim(), destination);
  }
</script>

<dialog bind:this={dialog} id="name-dialog" oncancel={(event) => { event.preventDefault(); oncancel(); }}>
  <form id="name-form" onsubmit={submit}>
    <span class="dialog-icon"><Icon name="plus" size={22} /></span>
    <h2>{creating ? 'Create report' : duplicate ? 'Save a report copy' : renaming ? `Rename asset: ${TYPES[request.type].label}` : `Add node: ${TYPES[request.type].label}`}</h2>
    <p>{creating ? 'Start with Workbook source → Import workbook data → Build Excel report. Configure the nodes with your own workbook and template before running.' : duplicate ? 'Create an independent copy with its own outputs.' : renaming ? 'Change this asset’s name. Its connections stay linked; past runs keep the old name.' : 'Choose a unique name for this node.'}</p>
    <label class="field">Name
      <input
        id="new-name"
        bind:this={nameInput}
        bind:value={name}
        required
        pattern="[A-Za-z_][A-Za-z0-9_]*"
        autocomplete="off"
        placeholder="regional_summary"
        oninput={() => nameInput.setCustomValidity('')}
      />
      <small>Letters, numbers, and underscores. Start with a letter or underscore.</small>
    </label>
    {#if reportAction}
      <label class="field">Save to
        <select id={creating ? 'create-report-location' : 'copy-report-location'} bind:value={destination} onchange={() => nameInput.setCustomValidity('')}>
          <option value="local">Local reports folder</option>
          <option value="shared" disabled={!sharedAvailable}>Shared reports folder</option>
        </select>
        <small>{creating ? 'Creates a new report folder. Workbook paths can be local files or shared files.' : 'Your current settings and SQL are copied. The original report stays in place.'}</small>
      </label>
    {/if}
    <div class="dialog-actions">
      <button type="button" class="button secondary" onclick={oncancel}>Cancel</button>
      <button type="submit" class="button primary">{creating ? 'Create report' : duplicate ? 'Save copy' : renaming ? 'Rename asset' : 'Add node'}</button>
    </div>
  </form>
</dialog>

<style>
  dialog {
    width: 390px;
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
    margin: 16px 0 10px;
    font-size: 21px;
    letter-spacing: -.5px;
  }

  p {
    color: var(--muted);
    font-size: 14px;
    line-height: 1.6;
    margin-bottom: 22px;
  }

  .dialog-icon {
    display: grid;
    place-items: center;
    width: 42px;
    height: 42px;
    border-radius: 10px;
    color: var(--accent);
    background: var(--accent-soft);
  }

  .dialog-actions {
    display: flex;
    justify-content: flex-end;
    gap: 9px;
    margin-top: 24px;
  }
</style>
