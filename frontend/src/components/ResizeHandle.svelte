<script>
  import { clampSize } from '../lib/panels.js';

  let { orientation, label, value, min, max = Infinity, reverse = false, onresize, onreset } = $props();
  let drag = $state(null);
  const accessibleMax = $derived(Number.isFinite(max) ? max : value + 1000);

  function position(event) {
    return orientation === 'vertical' ? event.clientX : event.clientY;
  }

  function pageScroll() {
    return orientation === 'vertical' ? window.scrollX : window.scrollY;
  }

  function start(event) {
    if (event.button !== 0) return;
    event.preventDefault();
    drag = { position: position(event), scroll: pageScroll(), value };
    event.currentTarget.setPointerCapture?.(event.pointerId);
  }

  function move(event) {
    if (!drag) return;
    const delta = (position(event) - drag.position + pageScroll() - drag.scroll)
      * (reverse ? -1 : 1);
    onresize(clampSize(drag.value + delta, min, max));
  }

  function keydown(event) {
    const decrease = orientation === 'vertical' ? 'ArrowLeft' : 'ArrowUp';
    const increase = orientation === 'vertical' ? 'ArrowRight' : 'ArrowDown';
    let next;
    if (event.key === decrease) next = value + (reverse ? 16 : -16);
    else if (event.key === increase) next = value + (reverse ? -16 : 16);
    else if (event.key === 'Home') next = min;
    else if (event.key === 'End') next = accessibleMax;
    else if (event.key === 'Escape') { drag = null; return; }
    else return;
    event.preventDefault();
    onresize(clampSize(next, min, max));
  }
</script>

<svelte:window
  onpointermove={move}
  onpointerup={(event) => { move(event); drag = null; }}
  onpointercancel={() => { drag = null; }}
  onblur={() => { drag = null; }}
/>

<!-- A focusable separator is the keyboard-operated WAI-ARIA window splitter. -->
<!-- svelte-ignore a11y_no_noninteractive_tabindex, a11y_no_noninteractive_element_interactions -->
<div
  class="resize-handle"
  class:dragging={Boolean(drag)}
  role="separator"
  tabindex="0"
  aria-label={label}
  aria-orientation={orientation}
  aria-valuenow={value}
  aria-valuemin={min}
  aria-valuemax={accessibleMax}
  aria-valuetext={`${value} pixels`}
  title="Drag to resize · arrow keys to adjust · double-click to reset"
  onpointerdown={start}
  onkeydown={keydown}
  ondblclick={onreset}
></div>

<style>
  .resize-handle {
    display: grid;
    place-items: center;
    min-width: 12px;
    min-height: 12px;
    border-radius: 5px;
    touch-action: none;
    user-select: none;
  }

  .resize-handle::before {
    content: '';
    border-radius: 3px;
    background: var(--border);
  }

  [aria-orientation="vertical"] {
    cursor: ew-resize;
  }

  [aria-orientation="vertical"]::before {
    width: 3px;
    height: 30px;
  }

  [aria-orientation="horizontal"] {
    cursor: ns-resize;
  }

  [aria-orientation="horizontal"]::before {
    width: 36px;
    height: 3px;
  }

  .resize-handle:hover, .resize-handle:focus-visible, .dragging {
    background: var(--accent-soft);
    outline: none;
  }

  .resize-handle:hover::before, .resize-handle:focus-visible::before, .dragging::before {
    background: var(--accent);
  }
</style>
