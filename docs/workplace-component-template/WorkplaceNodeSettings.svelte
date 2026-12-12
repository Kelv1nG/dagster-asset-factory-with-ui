<script>
  import SettingField from './SettingField.svelte';

  let { node, invalidValues, busy, onfield } = $props();
</script>

<SettingField
  field={{
    key: 'operation',
    label: 'Operation',
    kind: 'text',
    value: node.settings.operation ?? '',
    required: true,
  }}
  nodeId={node.id}
  {invalidValues}
  disabled={busy}
  onchange={(key, value) => onfield(node, key, value)}
/>
