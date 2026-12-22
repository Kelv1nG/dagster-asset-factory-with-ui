import { Component, Input } from '@angular/core';
import { api } from '../lib/api.js';
import { addonFor, nodeAppearance } from '../lib/addons.mjs';
import { sourceFilename } from '../lib/settings.js';
import { IconComponent } from './icon.component';
import { StatusBadgeComponent } from './status-badge.component';
import { OutlookOriginComponent } from './outlook-origin.component';

@Component({
  selector: 'wb-assets-view',
  templateUrl: './assets-view.component.html',
  styleUrl: './assets-view.component.css',
  imports: [IconComponent, StatusBadgeComponent, OutlookOriginComponent],
})
export class AssetsViewComponent {
  @Input() nodes: any;

  @Input() addons: any[] = [];

  @Input() edges: any;

  @Input() outputs: any;

  @Input() statuses: any;

  @Input() month: any;

  @Input() workspacePath: any;

  @Input() onfeedback: any;

  opening: any = {};

  outputStages = {
    excel_report: 'reports',
    dbt_table: 'processed',
    excel_table: 'inputs',
    email_table: 'inputs',
    source: 'sources',
  };

  stageFor(node: any) {
    if (Object.hasOwn(this.outputStages, node.type)) return this.outputStages[node.type];
    return addonFor(this.addons, node.type)?.output === 'processed_workbook' ? 'processed' : undefined;
  }

  rank(node: any): number {
    if (node.type === "excel_report") return 0;
    if (node.type === "excel_table" || node.type === "email_table") return 2;
    if (node.type === "source") return 3;
    return 1;
  }

  get assets() {
    return this.nodes
      .map((node) => {
        const file = this.fileFor(node);
        const body = file?.mail_role === 'metadata'
          ? this.outputs.find((other) => other.mail_role === 'body' && other.asset_id === node.id &&
              other.mail_revision === file.mail_revision && other.run_id === file.run_id)
          : null;
        const partial = node.type === 'excel_report'
          ? this.outputs.find(other => other.partial && other.asset_id === node.id) : null;
        return { node, file, body, partial, folder: this.folderFor(file) };
      })
      .sort(
        (left, right) =>
          this.rank(left.node) - this.rank(right.node),
      );
  }

  get folders() {
    return new Set(this.assets.filter(({ folder }) => folder).map(({ folder }) => folder));
  }

  get reportFolders() {
    return new Set(
      this.assets
        .filter(({ file, folder }) => file?.stage === 'reports' && folder)
        .map(({ folder }) => folder),
    );
  }

  get featuredFolder() {
    return this.folders.size === 1
      ? [...this.folders][0]
      : this.reportFolders.size === 1
        ? [...this.reportFolders][0]
        : null;
  }

  folderFor(file: any) {
    if (!file?.path || file.available === false) return null;
    let path = file.path;
    if (file.legacy) {
      if (!this.workspacePath) return null;
      const separator = this.workspacePath.includes('\\') ? '\\' : '/';
      path = this.workspacePath.replace(/[\\/]+$/, '') + separator + path.replace(/[\\/]/g, separator);
    }
    const lastSeparator = Math.max(path.lastIndexOf('/'), path.lastIndexOf('\\'));
    if (lastSeparator < 0) return null;
    const root = lastSeparator === 0 || (lastSeparator === 2 && path[1] === ':');
    return path.slice(0, lastSeparator + Number(root));
  }

  async copyFolder(folder: any) {
    try {
      await navigator.clipboard.writeText(folder);
      this.onfeedback('Folder path copied.');
    } catch {
      this.onfeedback('Could not copy automatically. Select the folder path to copy it.');
    }
  }

  async openWorkbook(file: any) {
    this.opening[file.open_url] = true;
    try {
      await api(file.open_url, 'POST');
    } catch (error) {
      this.onfeedback(error.message);
    } finally {
      delete this.opening[file.open_url];
    }
  }

  fileFor(node: any) {
    if (node.settings.outlook) {
      return this.outputs.find((file) => file.stage === 'sources' && file.artifact_type === 'mail' && file.asset_id === node.id);
    }
    if (node.settings.attachment) {
      return this.outputs.find((file) => file.attachment_revision && file.asset_id === node.id);
    }
    const stage = this.stageFor(node);
    if (!stage || node.settings.addon) {
      return this.outputs.filter(file => file.stage === (stage || 'processed') && file.asset_id === node.id)
        .sort((a, b) => Number(b.published_at || 0) - Number(a.published_at || 0))[0];
    }
    const name =
      node.type === 'source'
        ? sourceFilename(node)
        : node.type === 'excel_report'
          ? node.settings.output_filename
          : `${node.name}.xlsx`;
    const hasDate =
      name?.includes('{{') &&
      (node.type === 'excel_report' ||
        (node.type === 'source' && node.settings.filename_mode === 'original'));
    const latestDatedFile = hasDate
      ? this.outputs
          .filter((file) => file.stage === stage && file.asset_id === node.id && !file.partial)
          .reduce(
            (latest, file) =>
              latest === null || Number(file.published_at || 0) > Number(latest.published_at || 0)
                ? file
                : latest,
            null,
          )
      : null;
    return (
      this.outputs.find((file) => file.stage === stage && file.name === name && file.asset_id === node.id) ||
      latestDatedFile ||
      this.outputs.find((file) => file.stage === stage && file.name === name && !file.asset_id)
    );
  }

  readonly api = api;

  appearance(node: any) {
    return nodeAppearance(node, this.addons);
  }

  readonly sourceFilename = sourceFilename;

  parentsForRow(node: any) {
    return this.edges
      .filter((edge) => edge.target === node.id)
      .map((edge) => edge.source.replace('source:', ''));
  }
}
