<script>
  import Icon from './Icon.svelte';
  import StatusBadge from './StatusBadge.svelte';
  import { api } from '../lib/api.js';
  import { TYPES } from '../lib/graph.mjs';
  import { sourceFilename } from '../lib/settings.js';

  let { nodes, edges, outputs, statuses, month, workspacePath, onfeedback } = $props();
  let opening = $state({});

  const outputStages = { excel_report: 'reports', dbt_table: 'processed', excel_table: 'inputs', source: 'sources' };
  const assetTypeOrder = Object.keys(outputStages);
  const assets = $derived(nodes
    .map((node) => {
      const file = fileFor(node);
      return { node, file, folder: folderFor(file) };
    })
    .sort((left, right) => assetTypeOrder.indexOf(left.node.type) - assetTypeOrder.indexOf(right.node.type)));
  const folders = $derived(new Set(assets.filter(({ folder }) => folder).map(({ folder }) => folder)));
  const reportFolders = $derived(new Set(assets
    .filter(({ file, folder }) => file?.stage === 'reports' && folder)
    .map(({ folder }) => folder)));
  const featuredFolder = $derived(folders.size === 1 ? [...folders][0]
    : reportFolders.size === 1 ? [...reportFolders][0] : null);

  function folderFor(file) {
    if (!file?.path || file.available === false) return null;
    let path = file.path;
    if (file.legacy) {
      if (!workspacePath) return null;
      const separator = workspacePath.includes('\\') ? '\\' : '/';
      path = workspacePath.replace(/[\\/]+$/, '') + separator + path.replace(/[\\/]/g, separator);
    }
    const lastSeparator = Math.max(path.lastIndexOf('/'), path.lastIndexOf('\\'));
    if (lastSeparator < 0) return null;
    const root = lastSeparator === 0 || (lastSeparator === 2 && path[1] === ':');
    return path.slice(0, lastSeparator + Number(root));
  }

  async function copyFolder(folder) {
    try {
      await navigator.clipboard.writeText(folder);
      onfeedback('Folder path copied.');
    } catch {
      onfeedback('Could not copy automatically. Select the folder path to copy it.');
    }
  }

  async function openWorkbook(file) {
    opening[file.open_url] = true;
    try {
      await api(file.open_url, 'POST');
    } catch (error) {
      onfeedback(error.message);
    } finally {
      delete opening[file.open_url];
    }
  }

  function fileFor(node) {
    const stage = outputStages[node.type];
    const name = node.type === 'source' ? sourceFilename(node)
      : node.type === 'excel_report' ? node.settings.output_filename : `${node.name}.xlsx`;
    const hasDate = name?.includes('{{') && (node.type === 'excel_report'
      || (node.type === 'source' && node.settings.filename_mode === 'original'));
    const latestDatedFile = hasDate
      ? outputs.filter((file) => file.stage === stage && file.asset_id === node.id)
        .reduce((latest, file) => latest === null || Number(file.published_at || 0) > Number(latest.published_at || 0) ? file : latest, null)
      : null;
    return outputs.find((file) => file.stage === stage && file.name === name && file.asset_id === node.id)
      || latestDatedFile
      || outputs.find((file) => file.stage === stage && file.name === name && !file.asset_id);
  }
</script>

<section class="section-card" id="assets-view" aria-label="Report assets">
  <header class="section-card-heading assets-heading">
    <div>
      <h2>Report assets</h2>
      <p>Outputs for {month} · Status reflects the latest run for this month.</p>
      {#if featuredFolder}
        <div class="folder-line">
          <span>{folders.size > 1 ? 'Report output folder' : 'Output folder'}</span>
          <code>{featuredFolder}</code>
          <button class="button small secondary" type="button" onclick={() => copyFolder(featuredFolder)}>Copy path</button>
        </div>
      {:else if folders.size > 1}
        <p>Outputs are in multiple folders. Copy a folder path from the file list.</p>
      {:else}
        <p>No published output folders available for this period.</p>
      {/if}
    </div>
    <span class="count-tag">{nodes.length} assets</span>
  </header>
  <div class="table-scroll">
    <table>
      <thead><tr><th>Asset</th><th>Depends on</th><th>Latest run</th><th>Published file</th></tr></thead>
      <tbody>
        {#each assets as { node, file, folder } (node.id)}
          {@const type = TYPES[node.type]}
          {@const parents = edges.filter((edge) => edge.target === node.id).map((edge) => edge.source.replace('source:', ''))}
          <tr>
            <td>
              <div class="table-node">
                <span class="type-icon {type.color}"><Icon name={type.symbol} size={16} /></span>
                <div><strong>{node.name}</strong><small>{type.label}</small></div>
              </div>
            </td>
            <td>{parents.join(', ') || '—'}</td>
            <td><StatusBadge status={statuses[node.id]} /></td>
            <td>
              {#if file}
                <div class="file-actions">
                  {#if file.open_url}
                    <button class="link-button open-file" type="button" title={file.open_path || file.path}
                      disabled={opening[file.open_url]} onclick={() => openWorkbook(file)}>{file.name}</button>
                    {#if file.available !== false}
                      <a href={file.url} download aria-label={'Download ' + file.name}>Download</a>
                    {/if}
                  {:else if file.available !== false}
                    <a href={file.url} download title={file.path}>{file.name}</a>
                  {:else}
                    <span class="muted">File unavailable</span>
                  {/if}
                </div>
                {#if folders.size > 1 && folder}
                  <div class="folder-line file-folder">
                    <code>{folder}</code>
                    <button class="link-button" type="button" aria-label={'Copy folder path for ' + node.name}
                      onclick={() => copyFolder(folder)}>Copy folder path</button>
                  </div>
                {:else}
                  <small class="output-path">{file.path}</small>
                {/if}
              {:else}
                <span class="muted">No file yet</span>
              {/if}
            </td>
          </tr>
        {/each}
      </tbody>
    </table>
  </div>
</section>

<style>
  .assets-heading { align-items: flex-start; }
  .assets-heading > div { min-width: 0; }
  .folder-line {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 4px 10px;
    margin-top: 8px;
    font-size: 13px;
  }
  .folder-line code { min-width: 0; overflow-wrap: anywhere; user-select: all; }
  .file-actions { display: flex; flex-wrap: wrap; align-items: baseline; gap: 4px 10px; }
  .open-file { padding: 0; font-size: inherit; text-align: left; overflow-wrap: anywhere; }
  .file-folder { max-width: 440px; margin-top: 5px; }
  .output-path { display: block; margin-top: 5px; max-width: 440px; color: var(--muted); overflow-wrap: anywhere; }
</style>
