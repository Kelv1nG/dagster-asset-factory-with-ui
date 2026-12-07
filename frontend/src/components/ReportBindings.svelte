<script>
  import { bindingEntries, bindingNameError, bindingsFromYaml, bindingTypes } from '../lib/settings.js';

  let { settings, draft, disabled, onchange } = $props();
  const entries = $derived(draft ?? bindingEntries(settings));
  const yaml = $derived(bindingsFromYaml(settings));

  function add() {
    let number = 1;
    while (entries.some((entry) => entry.name === `binding_${number}`)) number++;
    onchange([...entries, { id: Symbol(), name: `binding_${number}`, type: 'row', sql: '' }]);
  }

  function update(id, field, value) {
    onchange(entries.map((entry) => entry.id === id ? { ...entry, [field]: value } : entry));
  }
</script>

<section aria-label="Report bindings">
  <p class="section-label">REPORT BINDINGS</p>
  {#if yaml}
    <p>A binding map uses a template expression. Edit bindings in YAML.</p>
    {#each bindingTypes as type}
      {#if typeof settings[`${type}_bindings`] === 'string'}
        <p><strong>{type} bindings</strong> <code>{settings[`${type}_bindings`]}</code></p>
      {/if}
    {/each}
  {/if}
  {#each entries as entry (entry.id)}
    {@const nameError = bindingNameError(entry, entries)}
    <fieldset data-binding disabled={disabled || yaml}>
      <legend>{entry.name || 'Binding'}</legend>
      <label class="field">
        <span>Name</span>
        <input data-binding-field="name" value={entry.name} aria-invalid={Boolean(nameError)}
          disabled={disabled || yaml} oninput={(event) => update(entry.id, 'name', event.currentTarget.value)} />
        {#if nameError}<small>{nameError}</small>{/if}
      </label>
      <label class="field">
        <span>Type</span>
        <select data-binding-field="type" value={entry.type} disabled={disabled || yaml}
          onchange={(event) => update(entry.id, 'type', event.currentTarget.value)}>
          {#each bindingTypes as type}
            <option value={type}>{type[0].toUpperCase() + type.slice(1)}</option>
          {/each}
        </select>
      </label>
      <label class="field">
        <span>SQL</span>
        <textarea data-binding-field="sql" rows="3" spellcheck="false" value={entry.sql}
          disabled={disabled || yaml} aria-invalid={!entry.sql.trim()}
          oninput={(event) => update(entry.id, 'sql', event.currentTarget.value)}></textarea>
        {#if !entry.sql.trim()}<small>Enter a SQL query.</small>{/if}
      </label>
      <button class="text-danger" disabled={disabled || yaml}
        onclick={() => onchange(entries.filter((other) => other.id !== entry.id))}>Remove</button>
    </fieldset>
  {/each}
  <button id="add-binding" class="button small secondary" disabled={disabled || yaml} onclick={add}>Add binding</button>
</section>

<style>
  fieldset { min-width: 0; margin: 12px 0; padding: 12px; border: 1px solid var(--border); border-radius: 6px; }
  legend { overflow-wrap: anywhere; font-weight: 600; }
  p { overflow-wrap: anywhere; }
</style>
