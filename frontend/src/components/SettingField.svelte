<script>
  let { field, nodeId, sources = {}, invalidValues, disabled, onchange } = $props();
  const draftKey = $derived(`${nodeId}:${field.key}`);
  const invalid = $derived(Object.hasOwn(invalidValues, draftKey));
  const value = $derived(
    invalid ? invalidValues[draftKey] : field.kind === 'json' ? JSON.stringify(field.value, null, 2) : field.value,
  );

  function fitColumns(element) {
    if (field.key !== 'columns') return;
    const view = element.ownerDocument.defaultView;
    const content = element.closest('.inspector-content');
    const extraction = element.closest('details');
    const resize = () => {
      if (extraction && !extraction.open) return;
      const style = view.getComputedStyle(element);
      const borders = parseFloat(style.borderTopWidth) + parseFloat(style.borderBottomWidth);
      element.style.height = 'auto';
      const naturalHeight = element.scrollHeight + (borders || 0);
      element.style.height = String(naturalHeight) + 'px';

      // Measure the other settings with the full list already in place.
      const lastChild = content?.lastElementChild;
      if (!lastChild) return;
      const padding = parseFloat(view.getComputedStyle(content).paddingBottom) || 0;
      const margin = parseFloat(view.getComputedStyle(lastChild).marginBottom) || 0;
      const usedHeight = lastChild.getBoundingClientRect().bottom - content.getBoundingClientRect().top
        + content.scrollTop + padding + margin;
      const spareHeight = Math.max(0, Math.floor(content.clientHeight - usedHeight));
      if (spareHeight) element.style.height = String(naturalHeight + spareHeight) + 'px';
    };
    const schedule = () => queueMicrotask(resize);
    let observedSize;
    const observer = typeof view?.ResizeObserver === 'function'
      ? new view.ResizeObserver(([entry]) => {
        const size = entry.contentRect.width + ':' + entry.contentRect.height;
        if (size === observedSize) return;
        observedSize = size;
        schedule();
      })
      : null;
    observer?.observe(content ?? element.parentElement);
    element.addEventListener('input', resize);
    content?.addEventListener('toggle', schedule, true);
    view?.addEventListener('resize', schedule);
    schedule();
    return {
      update: schedule,
      destroy() {
        observer?.disconnect();
        element.removeEventListener('input', resize);
        content?.removeEventListener('toggle', schedule, true);
        view?.removeEventListener('resize', schedule);
      },
    };
  }
</script>

<label class={field.key === 'columns' ? 'field column-headers-field' : 'field'}>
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
      use:fitColumns={value}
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

<style>
  .column-headers-field textarea {
    overflow-y: hidden;
    resize: none;
  }
</style>
