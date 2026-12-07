<script>
  import { onMount } from 'svelte';
  import ResizeHandle from './ResizeHandle.svelte';
  import { DEFAULT_PANELS, clampSize, loadPanels, savePanels } from '../lib/panels.js';

  let { editor, settings, activity, showSettings, activityOpen } = $props();
  let container;
  let sizes = $state(loadPanels());
  let bounds = $state({ width: 1000, height: 700 });
  const stacked = $derived(bounds.width < 680);
  const maxSettings = $derived(Math.max(240, Math.min(600, bounds.width - 332)));
  const maxActivity = $derived(Math.max(160, Math.min(1000, bounds.height - 252)));
  const settingsWidth = $derived(clampSize(sizes.settingsWidth, 240, maxSettings));
  const activityHeight = $derived(clampSize(sizes.activityHeight, 160, maxActivity));

  function measure() {
    const rect = container?.getBoundingClientRect();
    if (rect?.width && rect?.height) bounds = { width: rect.width, height: rect.height };
  }

  onMount(() => {
    measure();
    if (typeof ResizeObserver === 'undefined') return;
    const observer = new ResizeObserver(measure);
    observer.observe(container);
    return () => observer.disconnect();
  });

  function resize(key, value) {
    sizes[key] = value;
    savePanels({ settingsWidth: sizes.settingsWidth, activityHeight: sizes.activityHeight });
  }
</script>

<svelte:window onresize={measure} />

<div
  id="workbench-panels"
  class="panels"
  class:stacked
  bind:this={container}
  style:--settings-width={`${settingsWidth}px`}
  style:--activity-height={`${activityOpen ? activityHeight : 52}px`}
>
  <div class="editor-row" class:with-settings={showSettings && !stacked}>
    <div class="editor-pane">{@render editor()}</div>
    {#if showSettings}
      {#if !stacked}
        <ResizeHandle
          orientation="vertical"
          label="Resize asset settings"
          value={settingsWidth}
          min={240}
          max={maxSettings}
          reverse
          onresize={(value) => resize('settingsWidth', value)}
          onreset={() => resize('settingsWidth', DEFAULT_PANELS.settingsWidth)}
        />
      {/if}
      <div class="settings-pane">{@render settings()}</div>
    {/if}
  </div>

  {#if activityOpen}
    <ResizeHandle
      orientation="horizontal"
      label="Resize run activity"
      value={activityHeight}
      min={160}
      max={maxActivity}
      reverse
      onresize={(value) => resize('activityHeight', value)}
      onreset={() => resize('activityHeight', DEFAULT_PANELS.activityHeight)}
    />
  {:else}
    <div class="collapsed-gap"></div>
  {/if}
  <div class="activity-pane">{@render activity()}</div>
</div>

<style>
  .panels {
    display: grid;
    grid-template-rows: minmax(240px, auto) 12px var(--activity-height);
    height: auto;
    min-height: max(640px, calc(100dvh - 340px));
  }

  .editor-row {
    display: grid;
    grid-template-columns: minmax(0, 1fr);
    min-height: 0;
  }

  .editor-row.with-settings {
    grid-template-columns: minmax(320px, 1fr) 12px var(--settings-width);
  }

  .editor-pane, .settings-pane, .activity-pane {
    min-height: 0;
    min-width: 0;
    overflow: auto;
  }

  .editor-pane {
    overflow: visible;
  }

  .editor-pane :global(.canvas-panel) {
    height: auto;
    min-height: 100%;
  }

  .settings-pane :global(.inspector) {
    height: 100%;
    max-height: none;
  }

  .editor-pane :global(.canvas-scroll) {
    min-height: 0;
  }

  .activity-pane :global(.activity-panel) {
    height: 100%;
    margin-top: 0;
  }

  .collapsed-gap {
    height: 12px;
  }

  .panels.stacked {
    display: flex;
    flex-direction: column;
    gap: 0;
    height: auto;
  }

  .stacked .editor-row {
    display: flex;
    flex-direction: column;
    gap: 12px;
  }

  .stacked .editor-pane {
    height: auto;
    flex: none;
  }

  .stacked .settings-pane {
    height: 420px;
    flex: none;
  }

  .stacked .activity-pane {
    height: var(--activity-height);
    flex: none;
  }
</style>
