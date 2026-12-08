<script>
  import Icon from './Icon.svelte';
  import { TYPES, isNetworkSource, nodesFor, edgesFor, layoutFor } from '../lib/graph.mjs';
  import { title } from '../lib/api.js';

  let { config, layout, selected, statuses, busy, onselect, onmove, onconnect, ondisconnect, onadd, onarrange } = $props();
  let drag = $state(null);
  let canvasScroll = $state(null);
  let addButton = $state(null);
  let connection = $state(null);
  let menuOpen = $state(false);
  let menuPosition = $state({ top: 'auto', bottom: 'auto', right: '8px', maxHeight: '180px' });

  const nodes = $derived(nodesFor(config));
  const edges = $derived(edgesFor(config));
  const positions = $derived({ ...layoutFor(config), ...layout });
  const width = $derived(Math.max(650, ...Object.values(positions).map((position) => position.x + 260)));
  const height = $derived(Math.max(600, ...Object.values(positions).map((position) => position.y + 320)));

  function edgePath(edge) {
    const from = positions[edge.source];
    const to = positions[edge.target];
    if (!from || !to) return '';
    const start = from.x + 216;
    const end = to.x - 7;
    const curve = Math.max(40, Math.abs(end - start) * .5);
    return `M ${start} ${from.y + 53} C ${start + curve} ${from.y + 53}, ${end - curve} ${to.y + 53}, ${end} ${to.y + 53}`;
  }

  function startDrag(event, node) {
    onselect(node.id);
    if (busy || event.button !== 0) return;
    drag = {
      id: node.id,
      x: event.clientX,
      y: event.clientY,
      scrollX: window.scrollX,
      scrollY: window.scrollY,
      canvasScrollLeft: canvasScroll?.scrollLeft ?? 0,
      canvasScrollTop: canvasScroll?.scrollTop ?? 0,
      original: positions[node.id],
    };
  }

  function move(event) {
    if (!drag || busy) return;
    const dx = event.clientX - drag.x + window.scrollX - drag.scrollX
      + (canvasScroll?.scrollLeft ?? 0) - drag.canvasScrollLeft;
    const dy = event.clientY - drag.y + window.scrollY - drag.scrollY
      + (canvasScroll?.scrollTop ?? 0) - drag.canvasScrollTop;
    if (Math.abs(dx) + Math.abs(dy) < 4) return;
    onmove(drag.id, {
      x: Math.max(15, drag.original.x + dx),
      y: Math.max(15, drag.original.y + dy),
    });
  }

  function finishConnection(target) {
    if (!connection || busy) return;
    onconnect(connection, target);
    connection = null;
  }

  function release(event) {
    move(event);
    drag = null;
    if (!connection) return;
    const port = document.elementFromPoint(event.clientX, event.clientY)?.closest('.port-in');
    if (port) finishConnection(port.closest('[data-node]').dataset.node);
  }

  function removeEdge(edge) {
    if (busy) return;
    if (confirm(`Remove the dependency from ${edge.source} to ${edge.target}?`)) {
      ondisconnect(edge.source, edge.target);
    }
  }

  function keydown(event) {
    if (event.key === 'Escape') {
      drag = null;
      connection = null;
      menuOpen = false;
    }
  }

  function toggleMenu() {
    if (menuOpen) { menuOpen = false; return; }
    const rect = addButton.getBoundingClientRect();
    const belowTop = rect.bottom + 4;
    const below = window.innerHeight - belowTop - 4;
    const above = rect.top - 8;
    const placeAbove = below < 180 && above > below;
    menuPosition = {
      top: placeAbove ? 'auto' : `${belowTop}px`,
      bottom: placeAbove ? `${window.innerHeight - rect.top + 4}px` : 'auto',
      right: `${Math.max(8, window.innerWidth - rect.right)}px`,
      maxHeight: `${Math.max(0, placeAbove ? above : below)}px`,
    };
    menuOpen = true;
  }

  function subtitle(node) {
    const settings = node.settings;
    return settings.target_table || settings.dbt_model || settings.output_filename || settings.path || TYPES[node.type].label;
  }
</script>

<svelte:window
  onpointermove={move}
  onpointerup={release}
  onpointercancel={() => { drag = null; connection = null; }}
  onblur={() => { drag = null; }}
  onkeydown={keydown}
  onclick={(event) => { if (!event.target.closest('.add-menu')) menuOpen = false; }}
  onresize={() => { menuOpen = false; }}
  onscroll={() => { menuOpen = false; }}
/>

<section class="canvas-panel" aria-label="Workflow canvas">
  <header class="canvas-toolbar">
    <div><strong>Workflow canvas</strong><small>Connect steps to set their dependencies</small></div>
    <div class="canvas-actions">
      <button class="icon-button" disabled={busy} onclick={onarrange} title="Arrange nodes" aria-label="Arrange nodes"><Icon name="layout" size={16} /></button>
      <div class="add-menu">
        <button id="add-step" class="button small secondary" disabled={busy} aria-expanded={menuOpen} bind:this={addButton} onclick={toggleMenu}>
          <Icon name="plus" size={16} />Add node
        </button>
        {#if menuOpen}
          <div class="dropdown" style:top={menuPosition.top} style:bottom={menuPosition.bottom} style:right={menuPosition.right} style:max-height={menuPosition.maxHeight}>
            {#each Object.entries(TYPES) as [type, details]}
              <button data-add={type} onclick={() => { menuOpen = false; onadd(type); }}>{details.label}</button>
            {/each}
          </div>
        {/if}
      </div>
    </div>
  </header>

  {#if connection}
    <p class="connection-hint" role="status">Connect {connection} to an input port. Press Escape to cancel.</p>
  {/if}

  <div class="canvas-scroll" bind:this={canvasScroll}>
    <div class="canvas" style:width={`${width}px`} style:height={`${height}px`}>
      <svg class="edges" width={width} height={height} aria-label="Dependency connections">
        <defs>
          <marker id="arrowhead" markerWidth="7" markerHeight="7" refX="6" refY="3.5" orient="auto"><path d="M0 0L7 3.5 0 7" fill="var(--edge)" /></marker>
        </defs>
        {#each edges as edge (`${edge.source}:${edge.target}`)}
          <g class="edge">
            <path class="edge-line" d={edgePath(edge)} marker-end="url(#arrowhead)" />
            <path
              class="edge-hit"
              d={edgePath(edge)}
              role="button"
              tabindex={busy ? -1 : 0}
              aria-label={`Remove dependency from ${edge.source} to ${edge.target}`}
              onclick={() => removeEdge(edge)}
              onkeydown={(event) => { if (event.key === 'Enter') removeEdge(edge); }}
            ><title>Remove dependency: {edge.source} to {edge.target}</title></path>
          </g>
        {/each}
      </svg>

      {#each nodes as node (node.id)}
        {@const type = TYPES[node.type]}
        {@const status = statuses[node.id]}
        <article
          class="node"
          class:selected={selected === node.id}
          class:running={status === 'RUNNING'}
          class:failed={status === 'FAILURE'}
          data-node={node.id}
          style:left={`${positions[node.id].x}px`}
          style:top={`${positions[node.id].y}px`}
        >
          <button
            class="node-select"
            aria-label={`Configure ${node.name}`}
            aria-describedby={`node-tags-${node.id}`}
            onpointerdown={(event) => startDrag(event, node)}
            onclick={() => onselect(node.id)}
          >
            <span class="type-icon {type.color}"><Icon name={type.symbol} size={16} /></span>
            <span class="node-heading">
              <span class="node-tags" id={`node-tags-${node.id}`}>
                <span class="node-category">{type.category}</span>
                {#if isNetworkSource(node)}<span class="node-category network" data-tag="network">Network</span>{/if}
              </span>
              <strong>{node.name}</strong>
            </span>
          </button>
          <div class="node-subtitle">
            <span title={subtitle(node)}>{subtitle(node)}</span>
            <span class="node-state" data-status={status?.toLowerCase()}>
              {status === 'SUCCESS' ? '✓ Done' : status === 'RUNNING' && node.type === 'source' ? 'Getting file…' : status ? title(status.toLowerCase()) : 'Not run'}
            </span>
          </div>
          {#if node.type !== 'source'}
            <button
              class="port port-in"
              disabled={busy}
              aria-label={`Connect dependency to ${node.name}`}
              title="Input: connect an upstream step"
              onpointerdown={() => finishConnection(node.id)}
              onclick={(event) => { if (event.detail === 0) finishConnection(node.id); }}
            ></button>
          {/if}
          <button
            class="port port-out"
            class:connecting={connection === node.id}
            disabled={busy}
            aria-label={`Connect ${node.name} to another step`}
            title="Output: drag to another node’s input"
            onpointerdown={() => { connection = node.id; }}
            onclick={(event) => { if (event.detail === 0) connection = node.id; }}
          ></button>
        </article>
      {/each}
    </div>
  </div>

  <footer>
    <span class="legend"><i class="blue"></i>Source<i class="teal"></i>Import<i class="purple"></i>SQL<i class="orange"></i>Report</span>
    <span>Drag nodes to arrange · connect the ports</span>
  </footer>
</section>

<style>
  .canvas-panel {
    display: flex;
    flex-direction: column;
    min-width: 0;
    overflow: hidden;
    border: 1px solid var(--border);
    border-radius: 9px;
    background: var(--surface);
  }

  .canvas-toolbar {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    padding: 17px;
    border-bottom: 1px solid var(--border);
  }

  .canvas-toolbar strong {
    display: block;
    font-size: 14px;
  }

  .canvas-toolbar small {
    display: block;
    margin-top: 5px;
    color: var(--muted);
    font-size: 12px;
  }

  .canvas-actions {
    display: flex;
    align-items: center;
    gap: 8px;
  }

  .add-menu {
    position: relative;
  }

  .dropdown {
    position: fixed;
    z-index: 8;
    min-width: 180px;
    overflow-y: auto;
    padding: 5px;
    border: 1px solid var(--border);
    border-radius: 7px;
    background: var(--surface);
    box-shadow: var(--shadow);
  }

  .dropdown button {
    width: 100%;
    padding: 11px;
    text-align: left;
    border: 0;
    border-radius: 4px;
    background: none;
    color: var(--text);
    font-size: 14px;
  }

  .dropdown button:hover {
    background: var(--accent-soft);
  }

  .connection-hint {
    margin: 0;
    padding: 11px 17px;
    font-size: 12px;
    color: var(--accent);
    background: var(--accent-soft);
  }

  .canvas-scroll {
    overflow: auto;
    flex: 1;
    min-height: 480px;
    background-color: var(--canvas);
    background-image: radial-gradient(var(--grid) 1px, transparent 1px);
    background-size: 18px 18px;
  }

  .canvas {
    position: relative;
    isolation: isolate;
    min-width: 100%;
    min-height: 100%;
  }

  .edges {
    position: absolute;
    inset: 0;
    overflow: visible;
  }

  .edge-line {
    fill: none;
    stroke: var(--edge);
    stroke-width: 1.6;
    pointer-events: none;
  }

  .edge-hit {
    fill: none;
    stroke: transparent;
    stroke-width: 14;
    cursor: pointer;
    pointer-events: stroke;
  }

  .edge:hover .edge-line {
    stroke: var(--danger);
    stroke-width: 2;
  }

  .node {
    position: absolute;
    width: 210px;
    min-height: 108px;
    border: 1px solid var(--node-border);
    border-radius: 8px;
    background: var(--surface);
    box-shadow: var(--node-shadow);
  }

  .node.selected {
    border-color: var(--accent);
    box-shadow: 0 0 0 3px var(--accent-soft);
  }

  .node.running {
    border-color: var(--blue-text);
  }

  .node.failed {
    border-color: var(--danger);
  }

  .node-select {
    display: flex;
    align-items: center;
    gap: 9px;
    width: 100%;
    padding: 13px;
    border: 0;
    border-radius: 8px 8px 0 0;
    background: none;
    color: var(--text);
    text-align: left;
    cursor: grab;
    touch-action: none;
    user-select: none;
  }

  .node-heading {
    min-width: 0;
  }

  .node-tags {
    display: flex;
    flex-wrap: wrap;
    gap: 4px;
  }

  .node-category {
    display: inline-block;
    padding: 2px 5px;
    border-radius: 4px;
    background: var(--surface-raised);
    font-size: 9px;
    letter-spacing: .5px;
    text-transform: uppercase;
    color: var(--muted);
  }

  .node-category.network {
    background: var(--blue-soft);
    color: var(--blue-text);
  }

  .node-heading strong {
    display: block;
    overflow: hidden;
    text-overflow: ellipsis;
    max-width: 140px;
    margin-top: 4px;
    font-size: 14px;
    font-weight: 600;
  }

  .node-subtitle {
    display: flex;
    justify-content: space-between;
    gap: 6px;
    padding: 10px 12px;
    border-top: 1px solid var(--border);
    color: var(--muted);
    font-size: 12px;
  }

  .node-subtitle > span:first-child {
    overflow: hidden;
    white-space: nowrap;
    text-overflow: ellipsis;
    max-width: 120px;
  }

  .node-state {
    white-space: nowrap;
    font-size: 11px;
  }

  .node-state[data-status="success"] {
    color: var(--success);
  }

  .node-state[data-status="failure"] {
    color: var(--danger);
  }

  .node-state[data-status="running"] {
    color: var(--blue-text);
  }

  .port {
    position: absolute;
    top: 47px;
    width: 12px;
    height: 12px;
    padding: 0;
    border: 2px solid var(--surface);
    border-radius: 50%;
    background: var(--edge);
    box-shadow: 0 0 0 1px var(--node-border);
    cursor: crosshair;
    touch-action: none;
  }

  .port-in {
    left: -6px;
  }

  .port-out {
    right: -6px;
  }

  .port:hover, .port.connecting {
    background: var(--accent);
    box-shadow: 0 0 0 4px var(--accent-soft);
  }

  footer {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    padding: 12px 15px;
    border-top: 1px solid var(--border);
    color: var(--muted);
    font-size: 11px;
  }

  .legend {
    display: flex;
    gap: 6px;
    align-items: center;
  }

  .legend i {
    width: 7px;
    height: 7px;
    border-radius: 50%;
    margin-left: 5px;
  }

  .legend i.blue {
    background: var(--blue-text);
  }

  .legend i.teal {
    background: var(--accent);
  }

  .legend i.purple {
    background: var(--purple-text);
  }

  .legend i.orange {
    background: var(--orange-text);
  }

  @media (max-width: 1150px) {
    .canvas-toolbar small, footer > span:last-child {
      display: none;
    }
  }

  @media (max-width: 600px) {
    .canvas-scroll {
      min-height: 390px;
    }
  }
</style>
