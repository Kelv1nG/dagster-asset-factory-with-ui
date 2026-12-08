<script>
  import { onMount } from 'svelte';
  import ResizeHandle from './ResizeHandle.svelte';
  import { DEFAULT_PANELS, clampSize, loadPanels, savePanels } from '../lib/panels.js';

  let { editor, settings, activity, showSettings, activityOpen } = $props();
  let container;
  let sizes = $state(loadPanels());
  let bounds = $state({ width: 1000 });
  const stacked = $derived(bounds.width < 680);
  const maxSettings = $derived(Math.max(240, Math.min(600, bounds.width - 332)));
  const settingsWidth = $derived(clampSize(sizes.settingsWidth, 240, maxSettings));
  const activityHeight = $derived(clampSize(sizes.activityHeight, 160, 1000));
  const canvasHeight = $derived(Math.max(180, Math.round(sizes.canvasHeight)));

  function measure() {
    const rect = container?.getBoundingClientRect();
    if (rect?.width && rect.width !== bounds.width) bounds = { width: rect.width };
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
    savePanels({ settingsWidth: sizes.settingsWidth, activityHeight: sizes.activityHeight,
      canvasHeight: sizes.canvasHeight });
  }
</script>

<svelte:window onresize={measure} />

<div
  id="workbench-panels"
  class="panels"
  class:stacked
  class:collapsed={!activityOpen}
  bind:this={container}
  style:--settings-width={`${settingsWidth}px`}
  style:--editor-height={`${canvasHeight}px`}
  style:--activity-height={`${activityHeight}px`}
>
  <div class="editor-row" class:with-settings={showSettings && !stacked} class:stacked-settings={showSettings && stacked}>
    <div class="editor-pane" class:workflow={showSettings}>{@render editor()}</div>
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

  <ResizeHandle
    orientation="horizontal"
    label={showSettings ? 'Resize workflow canvas' : 'Resize upper panel'}
    value={canvasHeight}
    min={180}
    onresize={(value) => resize('canvasHeight', value)}
    onreset={() => resize('canvasHeight', DEFAULT_PANELS.canvasHeight)}
  />
  <div class="activity-pane">{@render activity()}</div>
  {#if activityOpen}
    <ResizeHandle
      orientation="horizontal"
      label="Resize run activity"
      value={activityHeight}
      min={160}
      max={1000}
      onresize={(value) => resize('activityHeight', value)}
      onreset={() => resize('activityHeight', DEFAULT_PANELS.activityHeight)}
    />
  {/if}
</div>

<style>
  .panels {
    display: grid;
    grid-template-rows: max-content 12px var(--activity-height) 12px;
    height: auto;
    min-height: 0;
  }

  .editor-row {
    display: grid;
    grid-template-columns: minmax(0, 1fr);
    height: var(--editor-height);
    min-height: 0;
    overflow: visible;
  }

  .editor-row.with-settings {
    grid-template-columns: minmax(320px, 1fr) 12px var(--settings-width);
  }

  .editor-pane, .settings-pane, .activity-pane {
    min-height: 0;
    min-width: 0;
    overflow: hidden;
  }

  .editor-pane {
    overflow: auto;
  }

  .editor-pane.workflow {
    overflow: hidden;
  }

  .settings-pane {
    position: sticky;
    top: 16px;
    align-self: start;
    height: var(--editor-height);
    max-height: min(650px, max(180px, calc(100dvh - 32px)));
  }

  .editor-pane :global(.canvas-panel) {
    height: 100%;
    min-height: 0;
  }

  .settings-pane :global(.inspector) {
    height: 100%;
    max-height: none;
    min-height: 0;
  }

  .editor-pane :global(.canvas-scroll) {
    min-height: 0;
  }

  .activity-pane :global(.activity-panel) {
    height: 100%;
    min-height: 0;
    margin-top: 0;
  }

  .panels.collapsed {
    grid-template-rows: max-content 12px max-content;
  }

  .panels.collapsed .activity-pane :global(.activity-panel) {
    height: auto;
  }

  .stacked .editor-row {
    grid-template-rows: minmax(0, 1fr);
  }

  .stacked .editor-row.stacked-settings {
    height: auto;
    grid-template-rows: var(--editor-height) minmax(180px, 320px);
    gap: 12px;
  }

  .stacked .settings-pane {
    position: static;
    align-self: stretch;
    height: auto;
    max-height: none;
  }
</style>
