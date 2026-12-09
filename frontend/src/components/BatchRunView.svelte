<script>
  import { title } from '../lib/api.js';

  let { records, batch, working, unfinished, onselect, onresume, onretry, onrun } = $props();
  const statusLabels = {
    QUEUED: 'Waiting', WAITING: 'Waiting', STARTING: 'Starting', RUNNING: 'Running',
    PAUSED: 'Paused', COMPLETE: 'Finished', SUCCESS: 'Succeeded', FAILURE: 'Failed',
    CANCELED: 'Canceled', INTERRUPTED: 'Interrupted',
  };
  const items = $derived(batch?.items || []);
  const failures = $derived(items.filter(({ status }) => ['FAILURE', 'INTERRUPTED'].includes(status)));
  const succeeded = $derived(items.filter(({ status }) => status === 'SUCCESS').length);

  function dateLabel(timestamp) {
    return new Date(timestamp).toLocaleString([], {
      month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit',
    });
  }
</script>

<section class="section-card" aria-label="Report batches">
  <header class="section-card-heading">
    <div><h2>Report batches</h2><p>See the results of reports submitted together.</p></div>
    {#if records.length > 1}
      <label>Batch
        <select value={batch?.id} onchange={(event) => onselect(event.currentTarget.value)}>
          {#each records as record (record.id)}
            <option value={record.id}>{dateLabel(record.created_at)} · {record.month} · {record.items.length} reports</option>
          {/each}
        </select>
      </label>
    {/if}
  </header>
  {#if batch}
    <div id="batch-details">
      <div class="batch-summary">
        <div>
          <strong>{batch.month} · {statusLabels[batch.status] || batch.status}</strong>
          <p aria-live="polite">{items.length} total · {succeeded} succeeded · {failures.length} failed</p>
        </div>
        {#if batch.status === 'PAUSED'}
          <button id="resume-batch" class="button primary" type="button" disabled={working}
            onclick={() => onresume(batch)}>Resume batch</button>
        {:else if batch.status === 'COMPLETE' && failures.length}
          <button id="retry-batch" class="button secondary" type="button" disabled={working || unfinished}
            onclick={() => onretry(failures, batch.month)}>Retry failed</button>
        {/if}
      </div>
      {#if batch.error}<p class="batch-error" role="status">{batch.error}</p>{/if}
      <div class="table-scroll">
        <table>
          <thead><tr><th>Report</th><th>Location</th><th>Status</th><th>Details</th></tr></thead>
          <tbody>
            {#each items as item (`${item.location}/${item.report_id}`)}
              <tr>
                <td>{title(item.report_id)}</td>
                <td>{title(item.location)}</td>
                <td>{statusLabels[item.status] || item.status}</td>
                <td>
                  {#if item.error}<div class="item-error">{item.error}</div>{/if}
                  {#if item.launch_id && ['SUCCESS', 'FAILURE', 'CANCELED', 'INTERRUPTED'].includes(item.status)}
                    <button class="link-button" type="button" onclick={() => onrun(item.launch_id)}
                      aria-label={`View ${title(item.report_id)} ${item.location} run`}>View run</button>
                  {/if}
                </td>
              </tr>
            {/each}
          </tbody>
        </table>
      </div>
    </div>
  {:else}
    <p class="batch-error">No report batches yet. Select reports on the Reports page to get started.</p>
  {/if}
</section>

<style>
  header { flex-wrap: wrap; }
  header label { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; font-size: 13px; }
  select { max-width: 100%; color: var(--text); background: var(--surface); border: 1px solid var(--border); padding: 6px; }
  .batch-summary { padding: 12px 20px; display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 10px; }
  .batch-summary p { margin: 5px 0 0; color: var(--muted); font-size: 13px; }
  .batch-error { margin: 12px 20px; color: var(--muted); }
  .item-error { overflow-wrap: anywhere; max-width: 42ch; }
</style>
