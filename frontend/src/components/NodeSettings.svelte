<script>
  import Icon from './Icon.svelte';
  import SettingField from './SettingField.svelte';
  import { TYPES } from '../lib/graph.mjs';
  import { FIELD_LABELS, fieldsFor, sourceFilename, stopBodyMode } from '../lib/settings.js';

  let { node, config, sql, invalidValues, busy, onfield, onsql, ondependency, onrename, onremove, onrun } = $props();
  const type = $derived(node ? TYPES[node.type] : null);
  const upstream = $derived(node ? Object.keys(config.steps).filter((name) => name !== node.id) : []);

  function changeDependency(event, name) {
    const checked = event.currentTarget.checked;
    if (!ondependency(name, node.id, checked)) event.currentTarget.checked = !checked;
  }
</script>

<aside class="inspector" id="inspector" aria-label="Node settings">
  {#if node}
    <header>
      <span class="type-icon {type.color}"><Icon name={type.symbol} size={17} /></span>
      <div><strong>{node.name}</strong><small>{type.label} settings</small></div>
    </header>
    <div class="inspector-content">
      <p class="section-label">CONFIGURATION</p>
      {#each fieldsFor(node) as field (field.key)}
        <SettingField
          {field}
          nodeId={node.id}
          sources={config.sources}
          {invalidValues}
          disabled={busy}
          onchange={(key, text) => onfield(node, key, text)}
        />
        {#if field.key === 'columns'}
          {@const stopMode = stopBodyMode(node.settings)}
          <label class="field">
            <span>{FIELD_LABELS.stop_body}</span>
            <select
              data-field="stop_body"
              disabled={busy}
              value={stopMode}
              onchange={(event) => onfield(node, 'stop_body', event.currentTarget.value)}
            >
              <option value="default">After two blank rows</option>
              <option value="stop_before">Stop before marker</option>
              <option value="stop_at">Stop at marker</option>
            </select>
          </label>
          {#if stopMode !== 'default'}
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
        {/if}
      {/each}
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
          Model SQL
          <textarea
            id="model-sql"
            class="sql-input"
            spellcheck="false"
            value={sql[node.id] || ''}
            disabled={busy || sql[node.id] === undefined}
            oninput={(event) => onsql(node.id, event.currentTarget.value)}
          ></textarea>
          <small>Uses the report’s monthly DuckDB database.</small>
        </label>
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
    max-height: 650px;
    border: 1px solid var(--border);
    border-radius: 9px;
    background: var(--surface);
    overflow: hidden;
  }

  header {
    display: flex;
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
