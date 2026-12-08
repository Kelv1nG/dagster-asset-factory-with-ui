<script>
  import Icon from './Icon.svelte';
  import StatusBadge from './StatusBadge.svelte';
  import { TYPES } from '../lib/graph.mjs';
  import { sourceFilename } from '../lib/settings.js';

  let { nodes, edges, outputs, statuses, month } = $props();

  function fileFor(node) {
    const stage = { source: 'sources', excel_table: 'inputs', dbt_table: 'processed', excel_report: 'reports' }[node.type];
    const name = node.type === 'source' ? sourceFilename(node)
      : node.type === 'excel_report' ? node.settings.output_filename : `${node.name}.xlsx`;
    const datedOriginal = node.type === 'source' && node.settings.filename_mode === 'original'
      && name.includes('{{');
    const latestDatedFile = datedOriginal
      ? outputs.filter((file) => file.stage === stage && file.asset_id === node.id)
        .reduce((latest, file) => latest === null || Number(file.published_at || 0) > Number(latest.published_at || 0) ? file : latest, null)
      : null;
    return outputs.find((file) => file.stage === stage && file.name === name && file.asset_id === node.id)
      || latestDatedFile
      || outputs.find((file) => file.stage === stage && file.name === name && !file.asset_id);
  }
</script>

<section class="section-card" id="assets-view" aria-label="Report assets">
  <header class="section-card-heading">
    <div><h2>Report assets</h2><p>Outputs for {month} · Status reflects the latest run for this month.</p></div>
    <span class="count-tag">{nodes.length} assets</span>
  </header>
  <div class="table-scroll">
    <table>
      <thead><tr><th>Asset</th><th>Depends on</th><th>Latest run</th><th>Published file</th></tr></thead>
      <tbody>
        {#each nodes as node (node.id)}
          {@const type = TYPES[node.type]}
          {@const file = fileFor(node)}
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
            <td>{#if file}<div>{#if file.available !== false}<a href={file.url} download title={file.path}>{file.name}</a>{:else}<span class="muted">File unavailable</span>{/if}<small class="output-path">{file.path}</small></div>{:else}<span class="muted">No file yet</span>{/if}</td>
          </tr>
        {/each}
      </tbody>
    </table>
  </div>
</section>

<style>
  .output-path { display: block; margin-top: 5px; max-width: 440px; color: var(--muted); overflow-wrap: anywhere; }
</style>
