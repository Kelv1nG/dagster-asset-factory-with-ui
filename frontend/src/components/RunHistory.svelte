<script>
  import Icon from './Icon.svelte';
  import StatusBadge from './StatusBadge.svelte';
  import { title } from '../lib/api.js';
  let { runs, reportId, location = 'local', selectedRun, onselect } = $props();
  const entries = $derived(reportId ? runs.filter((run) => run.report_id === reportId
    && (run.report_location || 'local') === location) : runs);

  function startedAt(run) {
    return new Date(run.created_at).toLocaleString([], {
      month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit',
    });
  }
</script>

<section class="section-card" id="runs-view" aria-label="Run history">
  <header class="section-card-heading">
    <div><h2>{reportId ? 'Run history' : 'Recent runs'}</h2><p>{reportId ? 'Runs for this report, across all periods.' : 'Individual runs across reports and periods.'}</p></div>
    <span class="count-tag">{entries.length} runs</span>
  </header>
  {#if entries.length}
    <div class="table-scroll">
      <table>
        <thead><tr>{#if !reportId}<th>Report</th>{/if}<th>Started</th><th>Period</th><th>Status</th><th>Duration</th><th>Details</th></tr></thead>
        <tbody>
          {#each entries as run (run.id)}
            <tr class:selected={selectedRun === run.id}>
              {#if !reportId}<td>{title(run.report_id)} · {title(run.report_location || 'local')}</td>{/if}
              <td>{startedAt(run)}</td>
              <td><strong>{run.month}</strong>{#if run.asset_id}<div>Asset: {run.asset_id}</div>{/if}</td>
              <td><StatusBadge status={run.status} /></td>
              <td>{run.duration !== undefined ? `${run.duration}s` : '—'}</td>
              <td>
                <button
                  class="link-button"
                  data-run={run.id}
                  aria-label={`View run ${run.month} ${run.status}`}
                  onclick={() => onselect(run)}
                ><code>{run.id.slice(0, 8)}</code></button>
              </td>
            </tr>
          {/each}
        </tbody>
      </table>
    </div>
  {:else}
    <div class="empty-state"><Icon name="history" size={30} /><strong>No runs yet</strong><p>Run your report to start building its history.</p></div>
  {/if}
</section>
