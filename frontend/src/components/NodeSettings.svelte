<script>
  import ReportBindings from './ReportBindings.svelte';
  import Icon from './Icon.svelte';
  import SettingField from './SettingField.svelte';
  import { api } from '../lib/api.js';
  import { TYPES } from '../lib/graph.mjs';
  import { FIELD_LABELS, excelSelectionMode, fieldsFor, sourceFilename, stopBodyMode } from '../lib/settings.js';

  let { node, config, sql, invalidValues, busy, bindingDraft, month, location, onbindings, onfield, onsql, ondependency, onrename, onremove, onrun } = $props();
  const type = $derived(node ? TYPES[node.type] : null);
  const upstream = $derived(node ? Object.keys(config.steps).filter((name) => name !== node.id) : []);
  const fields = $derived(node ? fieldsFor(node) : []);
  const bodyGroupOpen = new WeakMap();
  let outputPreview = $state(null);
  let outputError = $state('');
  const datedFilename = $derived(node?.type === 'excel_report' && node.settings.output_filename?.includes('{{'));
  const hasDelivery = $derived(node?.type === 'excel_report' && Boolean(node.settings.delivery_folder?.trim()));

  $effect(() => {
    outputPreview = null;
    outputError = '';
    if (!datedFilename && !hasDelivery) return;
    const request = {
      report_id: config.report_id, month, location, output_filename: node.settings.output_filename,
      report_storage: config.output_storage || {}, delivery_folder: node.settings.delivery_folder,
    };
    let current = true;
    const timer = setTimeout(async () => {
      try {
        const preview = await api('/api/output-preview', 'POST', request);
        if (current) outputPreview = preview;
      } catch (error) {
        if (current) outputError = error.message;
      }
    }, 150);
    return () => { current = false; clearTimeout(timer); };
  });

  function bodyDisclosure(element, settings) {
    element.open = bodyGroupOpen.get(settings) ?? stopBodyMode(settings) !== 'default';
    const remember = () => bodyGroupOpen.set(settings, element.open);
    element.addEventListener('toggle', remember);
    return { destroy: () => element.removeEventListener('toggle', remember) };
  }

  function revealInvalidDraft(element, invalid) {
    if (invalid) element.open = true;
    return {
      update(nextInvalid) {
        if (nextInvalid) element.open = true;
      },
    };
  }

  function changeDependency(event, name) {
    const checked = event.currentTarget.checked;
    if (!ondependency(name, node.id, checked)) event.currentTarget.checked = !checked;
  }
</script>

<aside class="inspector" class:excel-settings={node?.type === 'excel_table'} id="inspector" aria-label="Node settings">
  {#if node}
    <header>
      <span class="type-icon {type.color}"><Icon name={type.symbol} size={17} /></span>
      <div><strong>{node.name}</strong><small>{type.label} settings</small></div>
    </header>
    <div class="inspector-content">
      <p class="section-label">CONFIGURATION</p>
      {#each fields as field (node.type === 'excel_table' && (field.key === 'columns' || field.key === 'table_name') ? 'excel_selector' : field.key)}
        {#if node.type === 'excel_table' && (field.key === 'columns' || field.key === 'table_name')}
          {@const selectionMode = excelSelectionMode(node.settings)}
          {@const stopMode = stopBodyMode(node.settings)}
          {@const selectedHeaders = selectionMode === 'columns' && Array.isArray(field.value) ? field.value.length : null}
          {#key node.settings}
            <details class="settings-group" data-group="extraction" open>
              <summary><span class="summary-line"><span>How to extract</span><small>{selectionMode === 'columns' ? 'Column headers' : 'Excel Table'}{#if selectedHeaders !== null} · {selectedHeaders} selected{/if}</small></span></summary>
              <div class="settings-group-content">
                <label class="field">
                  <span>Extraction method</span>
                  <select
                    data-field="extraction_mode"
                    disabled={busy}
                    value={selectionMode}
                    onchange={(event) => onfield(node, 'extraction_mode', event.currentTarget.value)}
                  >
                    <option value="table_name">Excel Table</option>
                    <option value="columns">Column headers</option>
                  </select>
                </label>
                <SettingField
                  {field}
                  nodeId={node.id}
                  sources={config.sources}
                  {invalidValues}
                  disabled={busy}
                  onchange={(key, text) => onfield(node, key, text)}
                />
                {#if selectionMode === 'table_name'}
                  <p class="group-note">Excel Tables use their authored bounds. Choose Column headers to configure body rules.</p>
                {/if}
              </div>
            </details>
            {#if selectionMode === 'columns'}
              <details
                class="settings-group"
                data-group="body"
                use:bodyDisclosure={node.settings}
              >
                <summary><span class="summary-line"><span>Body rules</span><small>{stopMode === 'default' ? 'After blank rows' : stopMode === 'stop_before' ? 'Stop before marker' : 'Stop at marker'}</small></span></summary>
                <div class="settings-group-content">
                  <label class="field">
                    <span>{FIELD_LABELS.stop_body}</span>
                    <select
                      data-field="stop_body"
                      disabled={busy}
                      value={stopMode}
                      onchange={(event) => onfield(node, 'stop_body', event.currentTarget.value)}
                    >
                      <option value="default">After blank rows</option>
                      <option value="stop_before">Stop before marker</option>
                      <option value="stop_at">Stop at marker</option>
                    </select>
                  </label>
                  {#if stopMode === 'default'}
                    <label class="field">
                      <span>{FIELD_LABELS.blank_rows}</span>
                      <input
                        type="number"
                        data-field="blank_rows"
                        min="1"
                        step="1"
                        required
                        disabled={busy}
                        value={invalidValues[`${node.id}:blank_rows`] ?? node.settings.blank_rows ?? 2}
                        aria-invalid={Object.hasOwn(invalidValues, `${node.id}:blank_rows`)}
                        oninput={(event) => onfield(node, 'blank_rows', event.currentTarget.value)}
                      />
                      <small>Stop after this many consecutive rows are blank across the selected columns.</small>
                    </label>
                  {:else}
                    {@const markerHeader = node.settings.marker_header || ''}
                    {@const availableColumns = Array.isArray(field.value)
                      ? field.value.filter((column) => typeof column === 'string' && column.trim()) : []}
                    <SettingField
                      field={{ key: stopMode, label: FIELD_LABELS[stopMode], kind: 'text', value: node.settings[stopMode], required: true }}
                      nodeId={node.id}
                      {invalidValues}
                      disabled={busy}
                      onchange={(key, text) => onfield(node, key, text)}
                    />
                    {#if Array.isArray(field.value)}
                      <label class="field">
                        <span>{FIELD_LABELS.marker_header}</span>
                        <select
                          data-field="marker_header"
                          disabled={busy}
                          required
                          value={markerHeader}
                          onchange={(event) => onfield(node, 'marker_header', event.currentTarget.value)}
                        >
                          <option value="">Choose a column</option>
                          {#if markerHeader && !availableColumns.includes(markerHeader)}
                            <option value={markerHeader}>@{markerHeader} (from report YAML)</option>
                          {/if}
                          {#each availableColumns as column}
                            <option value={column}>@{column}</option>
                          {/each}
                        </select>
                        <small>@header refers to the selected output column to search.</small>
                      </label>
                    {:else}
                      <SettingField
                        field={{ key: 'marker_header', label: FIELD_LABELS.marker_header, kind: 'text', value: markerHeader, required: true }}
                        nodeId={node.id}
                        {invalidValues}
                        disabled={busy}
                        onchange={(key, text) => onfield(node, key, text)}
                      />
                      <small>Enter a header produced by the column list expression.</small>
                    {/if}
                  {/if}
                </div>
              </details>
            {/if}
          {/key}
        {:else if node.type === 'excel_table' && field.key === 'source'}
          <div class="excel-source-row">
            <SettingField
              {field}
              nodeId={node.id}
              sources={config.sources}
              {invalidValues}
              disabled={busy}
              onchange={(key, text) => onfield(node, key, text)}
            />
            <SettingField
              field={fields.find((item) => item.key === 'sheet')}
              nodeId={node.id}
              {invalidValues}
              disabled={busy}
              onchange={(key, text) => onfield(node, key, text)}
            />
          </div>
        {:else if node.type === 'excel_table' && field.key === 'column_types'}
          {@const overrides = node.settings.column_types}
          {@const overrideCount = overrides && typeof overrides === 'object' && !Array.isArray(overrides) ? Object.keys(overrides).length : 0}
          <details
            class="settings-group"
            data-group="excel-advanced"
            use:revealInvalidDraft={Object.hasOwn(invalidValues, node.id + ':column_types')}
          >
            <summary><span class="summary-line"><span>Advanced settings</span><small>{typeof overrides === 'string' && overrides.trim() ? 'Dynamic overrides' : overrideCount === 0 ? 'No overrides' : overrideCount + ' override' + (overrideCount === 1 ? '' : 's')}</small></span></summary>
            <div class="settings-group-content">
              <SettingField
                {field}
                nodeId={node.id}
                {invalidValues}
                disabled={busy}
                onchange={(key, text) => onfield(node, key, text)}
              />
            </div>
          </details>
        {:else if !(node.type === 'excel_table' && field.key === 'sheet' && fields[0]?.key === 'source')}
          <SettingField
            {field}
            nodeId={node.id}
            sources={config.sources}
            {invalidValues}
            disabled={busy}
            onchange={(key, text) => onfield(node, key, text)}
          />
        {/if}
        {#if node.type === 'excel_report' && field.key === 'output_filename'}
          <p class="group-note">Use an .xlsx filename. To include the report's business month end, enter {'Sales_{{ reporting_period.business_end:YYYY-MM-DD }}.xlsx'}.</p>
          {#if datedFilename && !hasDelivery}
            {#if outputError}<p class="group-note" role="status">{outputError}</p>{/if}
            {#if outputPreview?.report_path}
              <p class="group-note" data-output-filename-preview>Generated: {outputPreview.report_path}</p>
            {/if}
          {/if}
        {:else if field.key === 'delivery_folder'}
          <p class="group-note">Copy the finished workbook to a local or network folder. Add {'{period}'} as the final folder to keep months separate.</p>
          {#if hasDelivery && outputError}<p class="group-note" role="status">{outputError}</p>{/if}
          {#if outputPreview?.delivery_path}
            <p class="group-note" data-delivery-preview>Generated: {outputPreview.report_path}<br />Delivered: {outputPreview.delivery_path}</p>
          {/if}
        {/if}
      {/each}
      {#if node.type === 'excel_report'}
        <ReportBindings settings={node.settings} draft={bindingDraft} disabled={busy}
          onchange={(entries) => onbindings(node, entries)} />
      {/if}
      {#if node.type === 'source'}
        <label class="field">
          <span>Saved copy filename</span>
          <select
            data-field="filename_mode"
            disabled={busy}
            value={node.settings.filename_mode === 'original' ? 'original' : 'custom'}
            onchange={(event) => onfield(node, 'filename_mode', event.currentTarget.value)}
          >
            <option value="original">Keep original filename</option>
            <option value="custom">Use custom filename</option>
          </select>
          <small>The workbook is copied when this asset runs. Saved copy: {sourceFilename(node)}</small>
        </label>
        {#if node.settings.filename_mode !== 'original'}
          <SettingField
            field={{ key: 'output_filename', label: 'Custom filename', kind: 'text', value: sourceFilename(node) }}
            nodeId={node.id}
            sources={config.sources}
            {invalidValues}
            disabled={busy}
            onchange={(key, text) => onfield(node, key, text)}
          />
        {/if}
      {/if}
      {#if node.type === 'dbt_table'}
        <label class="field">
          <span>{FIELD_LABELS.target_table}</span>
          <input
            data-field="target_table"
            disabled={busy}
            required={node.settings.target_table != null}
            spellcheck="false"
            value={invalidValues[`${node.id}:target_table`] ?? node.settings.target_table ?? ''}
            aria-invalid={Object.hasOwn(invalidValues, `${node.id}:target_table`)}
            oninput={(event) => onfield(node, 'target_table', event.currentTarget.value)}
          />
          <small>{node.settings.target_table == null
            ? 'The dbt configuration chooses this destination until you set a schema.table name.'
            : 'Use schema.table.'}</small>
        </label>
        <label class="field">
          Model SQL
          <textarea
            id="model-sql"
            class="sql-input"
            spellcheck="false"
            value={sql[node.id] || ''}
            disabled={busy || sql[node.id] === undefined}
            oninput={(event) => onsql(node.id, event.currentTarget.value)}
          ></textarea>
          <small>{sql[node.id] === undefined
            ? 'This SQL model cannot be edited here. Edit it in its dbt project.'
            : 'Uses the report’s monthly DuckDB database.'}</small>
          {#if node.name !== node.settings.dbt_model}
            <small data-model-reference>Uses SQL model: {node.settings.dbt_model}</small>
          {/if}
        </label>
        <details class="settings-group" data-group="sql-advanced">
          <summary><span class="summary-line"><span>Advanced settings</span><small>Model and dbt project</small></span></summary>
          <div class="settings-group-content">
            <SettingField
              field={{ key: 'dbt_model', label: FIELD_LABELS.dbt_model, kind: 'text', value: node.settings.dbt_model, required: true }}
              nodeId={node.id}
              {invalidValues}
              disabled={busy}
              onchange={(key, text) => onfield(node, key, text)}
            />
            <SettingField
              field={{ key: 'project_dir', label: FIELD_LABELS.project_dir, kind: 'text', value: node.settings.project_dir ?? 'dbt' }}
              nodeId={node.id}
              {invalidValues}
              disabled={busy}
              onchange={(key, text) => onfield(node, key, text)}
            />
          </div>
        </details>
      {/if}
      {#if node.type !== 'source'}
        <hr />
        <p class="section-label">RUN AFTER</p>
        {#each upstream as name}
          <label class="dependency-item">
            <input
              type="checkbox"
              data-dependency={name}
              checked={(node.settings.depends_on || []).includes(name)}
              disabled={busy}
              onchange={(event) => changeDependency(event, name)}
            />
            {name}
          </label>
        {/each}
        <p class="inspector-note">Dependencies set execution order. SQL and bindings determine which tables a step reads.</p>
      {/if}
    </div>
    <footer>
      <span>Changes apply when saved</span>
      <button id="run-asset" class="button small secondary" disabled={busy} onclick={() => onrun(node.id)}>Run this asset</button>
      <button id="rename-node" class="button small secondary" disabled={busy} onclick={() => onrename(node)}>Rename</button>
      <button id="delete-node" class="text-danger" disabled={busy} onclick={() => onremove(node)}>Remove node</button>
    </footer>
  {:else}
    <p class="empty-inspector">Select a node on the canvas to configure its settings.</p>
  {/if}
</aside>

<style>
  .inspector {
    display: flex;
    flex-direction: column;
    min-width: 0;
    min-height: 0;
    height: 100%;
    max-height: none;
    border: 1px solid var(--border);
    border-radius: 9px;
    background: var(--surface);
    overflow: hidden;
  }

  header {
    display: flex;
    flex-shrink: 0;
    align-items: center;
    gap: 11px;
    padding: 18px;
    border-bottom: 1px solid var(--border);
  }

  header div {
    min-width: 0;
  }

  header strong {
    display: block;
    overflow: hidden;
    text-overflow: ellipsis;
    font-size: 14px;
  }

  header small {
    display: block;
    margin-top: 5px;
    color: var(--muted);
    font-size: 12px;
  }

  .inspector-content {
    padding: 18px;
    overflow: auto;
    flex: 1;
    min-height: 0;
  }

  .settings-group {
    margin: 8px 0 16px;
    border: 1px solid var(--border);
    border-radius: 6px;
    background: var(--surface-raised);
  }

  .settings-group summary {
    display: list-item;
    padding: 10px 12px;
    cursor: pointer;
  }

  .settings-group summary::marker {
    color: var(--muted);
  }

  .settings-group summary:focus-visible {
    outline: 3px solid var(--accent);
    outline-offset: 2px;
  }

  .settings-group summary .summary-line {
    display: inline-flex;
    align-items: center;
    gap: 8px;
    width: calc(100% - 28px);
    vertical-align: middle;
  }

  .settings-group summary .summary-line > span {
    font-size: 13px;
    font-weight: 600;
  }

  .settings-group summary small {
    margin-left: auto;
    color: var(--muted);
    font-size: 11px;
  }

  .settings-group-content {
    padding: 2px 12px 12px;
  }

  .group-note {
    margin: 4px 0 0;
    color: var(--muted);
    font-size: 12px;
    line-height: 1.5;
  }

  .excel-settings .inspector-content {
    display: flex;
    flex-direction: column;
    padding: 14px;
    scrollbar-gutter: stable;
  }

  .excel-settings .inspector-content > :global(.field) {
    margin-bottom: 12px;
  }

  .excel-source-row {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(min(100%, 126px), 1fr));
    gap: 10px;
    margin-bottom: 12px;
  }

  .excel-source-row :global(.field) {
    min-width: 0;
    margin-bottom: 0;
  }

  .excel-settings .settings-group {
    margin: 6px 0 10px;
  }

  .excel-settings .settings-group-content > :global(.field) {
    margin-bottom: 10px;
  }

  .excel-settings .settings-group-content > :global(.field:last-child) {
    margin-bottom: 0;
  }


  hr {
    border: 0;
    border-top: 1px solid var(--border);
    margin: 24px 0;
  }

  .dependency-item {
    display: flex;
    align-items: center;
    gap: 9px;
    margin: 12px 0;
    font-size: 14px;
    cursor: pointer;
  }

  .inspector-note {
    padding: 12px;
    border: 1px solid var(--border);
    border-radius: 6px;
    background: var(--surface-raised);
    color: var(--muted);
    font-size: 12px;
    line-height: 1.7;
  }

  footer {
    display: flex;
    flex-wrap: wrap;
    justify-content: space-between;
    align-items: center;
    gap: 8px;
    padding: 13px 16px;
    border-top: 1px solid var(--border);
    color: var(--muted);
    font-size: 11px;
  }

  .empty-inspector {
    margin: 0;
    padding: 26px;
    color: var(--muted);
    font-size: 14px;
    line-height: 1.7;
  }
</style>
