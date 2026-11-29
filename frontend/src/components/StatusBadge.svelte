<script>
  import { title } from '../lib/api.js';
  let { status = 'NOT_RUN', ready = false } = $props();
  const label = $derived(status === 'NOT_RUN' ? (ready ? 'Ready' : 'Not run') : title(status.toLowerCase()));
</script>

<span class="status" class:neutral={status === 'NOT_RUN'} data-status={status.toLowerCase()}>
  {label}
</span>
