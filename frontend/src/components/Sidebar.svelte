<script>
  import Icon from './Icon.svelte';
  import { title } from '../lib/api.js';

  let { workspace, reportId, reportLocation, view, busy, createBusy, working, theme, onreport, onview, oncreate, onduplicate, ontheme, onfolders } = $props();
</script>

<aside class="sidebar">
  <a class="brand" href="/">
    <span class="brand-mark">w</span>
    <span class="brand-name">Workbench<small>REPORT STUDIO</small></span>
  </a>

  <div class="workspace-badge">
    <Icon name="folder" />
    <div>
      <strong>{workspace?.name || 'Your sandbox'}</strong>
      <span>Personal workspace</span>
    </div>
    <span class="local-dot" title="Local workspace"></span>
  </div>

  <p class="nav-label">WORKSPACE</p>
  <button class="nav-button" class:active={view !== 'runs'} onclick={() => onview('workflow')} title="Reports">
    <Icon name="workflow" /><span>Reports</span><small>{workspace?.reports.length || 0}</small>
  </button>
  <button class="nav-button" class:active={view === 'runs'} onclick={() => onview('runs')} title="Run history">
    <Icon name="history" /><span>Run history</span>
  </button>

  <p class="nav-label">YOUR REPORTS</p>
  <div class="report-list">
    {#each workspace?.reports || [] as report (`${report.location || 'local'}/${report.id}`)}
      <button
        class="report-item"
        class:active={report.id === reportId && (report.location || 'local') === reportLocation}
        disabled={working}
        data-report={report.id}
        data-location={report.location || 'local'}
        onclick={() => onreport(report.id, report.location || 'local')}
      >
        <Icon name="workflow" size={16} /><span>{title(report.id)}<small>{title(report.location || 'local')}</small></span>
      </button>
    {/each}
    <button id="create-report" class="sidebar-add" disabled={createBusy} onclick={oncreate}>
      <Icon name="plus" size={16} />Create report
    </button>
    <button class="sidebar-add" disabled={busy} onclick={onduplicate}>
      <Icon name="copy" size={16} />Save a report copy
    </button>
  </div>

  <div class="sidebar-footer">
    <button class="theme-toggle" id="report-folders" disabled={busy} onclick={onfolders} title="Report folders">
      <Icon name="folder" /><span>Report folders</span>
    </button>
    <button class="theme-toggle" id="theme-toggle" onclick={ontheme} aria-label={`Switch to ${theme === 'dark' ? 'light' : 'dark'} theme`}>
      <Icon name={theme === 'dark' ? 'sun' : 'moon'} />
      <span>{theme === 'dark' ? 'Light appearance' : 'Dark appearance'}</span>
    </button>
    <div class="local-caption"><span class="local-dot"></span><strong>Runs on your computer</strong></div>
    <p>Your files. Your workspace.</p>
    <code title={workspace?.path}>{workspace?.path || 'Opening workspace…'}</code>
  </div>
</aside>

<style>
  .sidebar {
    position: fixed;
    inset: 0 auto 0 0;
    width: var(--sidebar-width);
    padding: 28px 18px 22px;
    display: flex;
    flex-direction: column;
    color: var(--sidebar-muted);
    background: var(--sidebar);
    border-right: 1px solid var(--sidebar-border);
    z-index: 10;
  }

  .brand {
    display: flex;
    gap: 12px;
    align-items: center;
    padding: 0 8px 28px;
    color: var(--sidebar-text);
    text-decoration: none;
  }

  .brand-mark {
    display: grid;
    place-items: center;
    width: 38px;
    height: 38px;
    border-radius: 11px;
    background: var(--accent);
    color: #08251d;
    font-size: 31px;
    font-weight: 650;
  }

  .brand-name {
    font-size: 21px;
    font-weight: 650;
    letter-spacing: -.5px;
  }

  .brand-name small {
    display: block;
    margin-top: 5px;
    color: var(--sidebar-muted);
    font-size: 10px;
    letter-spacing: 2px;
    font-weight: 500;
  }

  .workspace-badge {
    display: flex;
    align-items: center;
    gap: 10px;
    padding: 14px 10px;
    border: 1px solid var(--sidebar-border);
    border-radius: 8px;
    background: var(--sidebar-raised);
  }

  .workspace-badge div {
    min-width: 0;
  }

  .workspace-badge strong {
    display: block;
    overflow: hidden;
    text-overflow: ellipsis;
    color: var(--sidebar-text);
    font-size: 14px;
  }

  .workspace-badge div span {
    display: block;
    margin-top: 5px;
    font-size: 12px;
  }

  .workspace-badge > .local-dot {
    margin-left: auto;
  }

  .nav-label {
    margin: 29px 12px 13px;
    font-size: 11px;
    letter-spacing: 1.3px;
  }

  .nav-button, .report-item {
    display: flex;
    align-items: center;
    gap: 10px;
    width: 100%;
    border: 0;
    border-radius: 6px;
    background: transparent;
    color: inherit;
    text-align: left;
    font-size: 14px;
    padding: 12px;
  }

  .nav-button {
    margin-bottom: 5px;
  }

  .nav-button.active {
    background: var(--sidebar-active);
    color: var(--accent);
  }

  .nav-button small {
    margin-left: auto;
    font-size: 12px;
  }

  .report-item.active {
    background: var(--sidebar-raised);
    color: var(--sidebar-text);
  }

  .report-item span {
    overflow: hidden;
    text-overflow: ellipsis;
  }

  .report-item small { display: block; margin-top: 5px; color: var(--sidebar-muted); font-size: 11px; }

  .report-list { min-height: 0; overflow: auto; }

  .sidebar-add {
    display: flex;
    align-items: center;
    gap: 8px;
    padding: 15px 12px;
    border: 0;
    background: transparent;
    color: inherit;
    font-size: 12px;
  }

  .sidebar-footer {
    margin-top: auto;
    padding: 18px 8px 0;
    border-top: 1px solid var(--sidebar-border);
    font-size: 12px;
  }

  .theme-toggle {
    display: flex;
    align-items: center;
    gap: 10px;
    width: 100%;
    margin-bottom: 22px;
    padding: 10px;
    border: 1px solid var(--sidebar-border);
    border-radius: 6px;
    background: var(--sidebar-raised);
    color: var(--sidebar-text);
    font-size: 13px;
  }

  .local-caption {
    display: flex;
    align-items: center;
    gap: 8px;
  }

  .local-caption strong {
    color: var(--sidebar-text);
    font-size: 12px;
    font-weight: 500;
  }

  .sidebar-footer code {
    display: block;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    font-size: 11px;
  }

  @media (max-width: 820px) {
    .sidebar {
      padding: 24px 10px;
    }
    .brand {
      padding: 0 3px 28px;
    }
    .brand-name, .workspace-badge, .nav-label, .nav-button span, .nav-button small, .report-list, .sidebar-footer p, .sidebar-footer code, .local-caption, .theme-toggle span {
      display: none;
    }
    .nav-button {
      padding: 12px;
    }
    .sidebar-footer {
      padding: 14px 0 0;
    }
    .theme-toggle {
      padding: 10px;
      border: 0;
      background: none;
    }
  }
</style>
