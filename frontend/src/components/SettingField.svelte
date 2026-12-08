<script>
  let { field, nodeId, sources = {}, invalidValues, disabled, onchange } = $props();
  const draftKey = $derived(`${nodeId}:${field.key}`);
  const invalid = $derived(Object.hasOwn(invalidValues, draftKey));
  const value = $derived(
    invalid ? invalidValues[draftKey] : field.kind === 'json' ? JSON.stringify(field.value, null, 2) : field.value,
  );
</script>

<label class="field">
  <span>{field.label}</span>
  {#if field.kind === 'source'}
    <select data-field={field.key} {disabled} value={value} onchange={(event) => onchange(field.key, event.currentTarget.value)}>
      <option value="">Choose a workbook</option>
      {#each Object.keys(sources || {}) as name}
        <option value={name}>{name}</option>
      {/each}
    </select>
  {:else if field.kind === 'json'}
    <textarea
      data-field={field.key}
      {disabled}
      {value}
      rows={field.key.includes('bindings') ? 4 : 3}
      spellcheck="false"
      aria-invalid={invalid}
      onchange={(event) => onchange(field.key, event.currentTarget.value)}
    ></textarea>
  {:else}
    <input
      data-field={field.key}
      {disabled}
      {value}
      required={field.required}
      spellcheck="false"
      oninput={(event) => onchange(field.key, event.currentTarget.value)}
    />
  {/if}
  {#if field.key === 'path' || field.key === 'source_path'}
    <small>A local file or network path accessible from your computer. Dates use the same rules as column headers: {'{{ reporting_period.calendar_end:MMDD }}'}, {'{{ reporting_period.business_end:MMDDYYYY }}'}, or {'{{ (reporting_period - 1M).calendar_end:MMDDYYYY }}'}.</small>
  {:else if field.key === 'columns'}
    <small>Use the column names from Excel. Dates can use {'{{ reporting_period.business_end:MMDDYYYY }}'} or {'{{ (reporting_period - 1M).calendar_end:MMDDYYYY }}'}.</small>
  {:else if field.key === 'column_types'}
    <small>Optional. Leave {'{}'} to infer column types.</small>
  {:else if field.key === 'stop_at'}
    <small>The marker row is included in the imported table.</small>
  {/if}
</label>
