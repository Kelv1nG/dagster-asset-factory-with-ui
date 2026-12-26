import {
  Component,
  DoCheck,
  ElementRef,
  inject,
  Input,
  NgZone,
  OnDestroy,
  OnInit,
  output,
  ViewChild,
} from '@angular/core';
import { TYPES, OUTLOOK_APPEARANCE, OUTLOOK_CHOICE, ATTACHMENT_APPEARANCE, ATTACHMENT_CHOICE, attachmentFilename, isNetworkSource, nodesFor, edgesFor, layoutFor } from '../lib/graph.mjs';
import { nodeAppearance, stepAppearance } from '../lib/addons.mjs';
import { sourceFilename } from '../lib/settings.js';
import { title } from '../lib/api.js';
import { IconComponent } from './icon.component';

@Component({
  selector: 'wb-workflow-canvas',
  templateUrl: './workflow-canvas.component.html',
  styleUrl: './workflow-canvas.component.css',
  imports: [IconComponent],
  host: {
    '(window:pointercancel)': 'handleWindowPointercancel()',
    '(window:blur)': 'handleWindowBlur()',
    '(window:keydown)': 'keydown($event)',
    '(window:click)': 'handleWindowClick($event)',
    '(window:resize)': 'handleWindowResize()',
    '(window:scroll)': 'handleWindowScroll()',
  },
})
export class WorkflowCanvasComponent implements DoCheck, OnInit, OnDestroy {
  @Input() config: any;

  @Input() addons: any[] = [];

  @Input() layout: any;

  @Input() selected: any;
  @Input() selectedAssetIds: string[] = [];
  @Input() missingAssetIds: string[] = [];
  @Input() runDisabled = false;
  @Input() needsVariant = false;

  readonly toggleAsset = output<string>();
  readonly clearSelection = output<void>();
  readonly runSelected = output<void>();
  readonly addMissingAssets = output<void>();

  @Input() statuses: any;
  @Input() checkResults: any = {};

  checkSummary(id: string) {
    const names = Object.keys(this.config.checks?.[id] || {});
    if (!names.length) return null;
    const items = names.map(name => this.checkResults[id + ':' + name]);
    const failed = items.filter(item => ['FAILED', 'ERROR'].includes(item?.status)).length;
    const passed = items.filter(item => item?.status === 'PASSED').length;
    const status = failed ? 'failed' : passed === names.length ? 'passed' : 'pending';
    const label = names.length === 1 ? names[0] : names.length + ' checks';
    const detail = names.length === 1 ? (items[0]?.status || 'Not run').toLowerCase()
      : failed ? failed + ' failed' : passed + ' passed';
    return { label, detail, status };
  }

  focusedChecks = '';

  get comparisonInputs(): string[] {
    if (!this.focusedChecks || this.focusedChecks !== this.selected) return [];
    const rules = Object.values(this.config.checks?.[this.selected] || {});
    return [...new Set<string>(rules.flatMap((rule: any) => rule.compare_with || []))];
  }

  comparisonPath(input: string) {
    const from = this.positions[input], to = this.positions[this.selected];
    if (!from || !to) return '';
    const left = from.x < to.x;
    const x = from.x + (left ? 210 : 0), end = to.x + (left ? 0 : 210);
    const bend = left ? 54 : -54;
    return `M ${x} ${from.y + 80} C ${x + bend} ${from.y + 80}, ${end - bend} ${to.y + 124}, ${end} ${to.y + 124}`;
  }

  openChecks(event: Event, id: string) {
    this.focusedChecks = id;
    event.stopPropagation();
    this.onselect(id);
    requestAnimationFrame(() => {
      const panel = document.getElementById('asset-checks') as HTMLDetailsElement | null;
      if (panel) {
        panel.open = true;
        panel.querySelector('summary')?.focus();
      }
    });
  }

  @Input() busy: any;

  @Input() onselect: any;

  @Input() onmove: any;

  @Input() onconnect: any;

  @Input() ondisconnect: any;

  @Input() onadd: any;

  @Input() onarrange: any;

  drag: any = null;

  @ViewChild('canvasScrollRef', { static: true }) private canvasScrollRef?: ElementRef<HTMLElement>;
  get canvasScroll() {
    return this.canvasScrollRef?.nativeElement;
  }

  @ViewChild('addButtonRef', { static: true }) private addButtonRef?: ElementRef<HTMLButtonElement>;
  get addButton() {
    return this.addButtonRef?.nativeElement;
  }

  connection: any = null;

  menuOpen = false;

  menuPosition = { top: 'auto', bottom: 'auto', right: '8px', maxHeight: '180px' };

  private readonly zone = inject(NgZone);
  private readonly listeners = new AbortController();
  private geometryKey = '';

  nodes: ReturnType<typeof nodesFor> = [];
  edges: ReturnType<typeof edgesFor> = [];
  positions: Record<string, { x: number; y: number }> = {};
  width = 650;
  height = 600;

  ngOnInit(): void {
    this.zone.runOutsideAngular(() => {
      const signal = this.listeners.signal;
      window.addEventListener(
        'pointermove',
        (event) => {
          if (this.drag && !this.busy) this.zone.run(() => this.move(event));
        },
        { signal },
      );
      window.addEventListener(
        'pointerup',
        (event) => {
          if (this.drag || this.connection) this.zone.run(() => this.release(event));
        },
        { signal },
      );
    });
  }

  ngOnDestroy(): void {
    this.listeners.abort();
  }

  ngDoCheck(): void {
    // Draft settings and positions can be edited in place. Reuse geometry
    // while polling run status or editing fields that do not affect layout.
    if (this.focusedChecks !== this.selected) this.focusedChecks = '';
    this.nodes = nodesFor(this.config);
    this.edges = edgesFor(this.config);
    const key = JSON.stringify([this.nodes.map(({ id }) => id), this.edges, this.layout]);
    if (key === this.geometryKey) return;
    this.geometryKey = key;
    this.positions = { ...layoutFor(this.config), ...this.layout };
    this.width = Math.max(650, ...Object.values(this.positions).map(({ x }) => x + 260));
    this.height = Math.max(600, ...Object.values(this.positions).map(({ y }) => y + 320));
  }

  edgePath(edge: { source: string; target: string }) {
    const from = this.positions[edge.source];
    const to = this.positions[edge.target];
    if (!from || !to) return '';
    const start = from.x + 216;
    const end = to.x - 7;
    const curve = Math.max(40, Math.abs(end - start) * 0.5);
    return `M ${start} ${from.y + 53} C ${start + curve} ${from.y + 53}, ${end - curve} ${to.y + 53}, ${end} ${to.y + 53}`;
  }

  nodeClick(event: MouseEvent, id: string) {
    const target = event.target as Element;
    if (target.closest('.port')) return;
    if (event.ctrlKey || event.metaKey) {
      if (!this.busy) this.toggleAsset.emit(id);
    } else if (target.closest('.node-select')) {
      this.onselect(id);
    }
  }

  toggleWithSpace(event: Event, id: string) {
    // Suppress the button's default click so Space leaves Settings unchanged.
    event.preventDefault();
    if (!this.busy && !(event as KeyboardEvent).repeat) this.toggleAsset.emit(id);
  }

  startDrag(event: PointerEvent, node: { id: string }) {
    if (event.ctrlKey || event.metaKey) return;
    this.onselect(node.id);
    if (this.busy || event.button !== 0) return;
    this.drag = {
      id: node.id,
      x: event.clientX,
      y: event.clientY,
      scrollX: window.scrollX,
      scrollY: window.scrollY,
      canvasScrollLeft: this.canvasScroll?.scrollLeft ?? 0,
      canvasScrollTop: this.canvasScroll?.scrollTop ?? 0,
      original: this.positions[node.id],
    };
  }

  move(event: PointerEvent) {
    if (!this.drag || this.busy) return;
    const dx =
      event.clientX -
      this.drag.x +
      window.scrollX -
      this.drag.scrollX +
      (this.canvasScroll?.scrollLeft ?? 0) -
      this.drag.canvasScrollLeft;
    const dy =
      event.clientY -
      this.drag.y +
      window.scrollY -
      this.drag.scrollY +
      (this.canvasScroll?.scrollTop ?? 0) -
      this.drag.canvasScrollTop;
    if (Math.abs(dx) + Math.abs(dy) < 4) return;
    this.onmove(this.drag.id, {
      x: Math.max(15, this.drag.original.x + dx),
      y: Math.max(15, this.drag.original.y + dy),
    });
  }

  finishConnection(target: any) {
    if (!this.connection || this.busy) return;
    this.onconnect(this.connection, target);
    this.connection = null;
  }

  release(event: PointerEvent) {
    this.move(event);
    this.drag = null;
    if (!this.connection) return;
    const port = document.elementFromPoint(event.clientX, event.clientY)?.closest('.port-in');
    const target = port?.closest<HTMLElement>('[data-node]')?.dataset['node'];
    if (target) this.finishConnection(target);
  }

  removeEdge(edge: { source: string; target: string }) {
    if (this.busy) return;
    if (confirm(`Remove the dependency from ${edge.source} to ${edge.target}?`)) {
      this.ondisconnect(edge.source, edge.target);
    }
  }

  keydown(event: any) {
    if (event.key === 'Escape') {
      this.drag = null;
      this.connection = null;
      this.menuOpen = false;
    }
  }

  toggleMenu() {
    if (this.menuOpen) {
      this.menuOpen = false;
      return;
    }
    const rect = this.addButton.getBoundingClientRect();
    const belowTop = rect.bottom + 4;
    const below = window.innerHeight - belowTop - 4;
    const above = rect.top - 8;
    const placeAbove = below < 180 && above > below;
    this.menuPosition = {
      top: placeAbove ? 'auto' : `${belowTop}px`,
      bottom: placeAbove ? `${window.innerHeight - rect.top + 4}px` : 'auto',
      right: `${Math.max(8, window.innerWidth - rect.right)}px`,
      maxHeight: `${Math.max(0, placeAbove ? above : below)}px`,
    };
    this.menuOpen = true;
  }

  subtitle(node: any) {
    const settings = node.settings;
    if (node.type === 'source' && settings.addon) return sourceFilename(node, this.addons);
    if (settings.outlook) return settings.outlook.folder || OUTLOOK_APPEARANCE.label;
    if (settings.attachment) return attachmentFilename(settings.attachment) || ATTACHMENT_APPEARANCE.label;
    return (
      settings.target_table ||
      settings.dbt_model ||
      settings.output_filename ||
      settings.path ||
      this.appearance(node.type).label
    );
  }

  appearance(type: string) { return stepAppearance(type, this.addons); }

  nodeAppearance(node: any) {
    return nodeAppearance(node, this.addons);
  }

  get choices() {
    return [...Object.entries(TYPES), [OUTLOOK_CHOICE, OUTLOOK_APPEARANCE], [ATTACHMENT_CHOICE, ATTACHMENT_APPEARANCE],
      ...this.addons.map((addon) => [addon.id, this.appearance(addon.id)])];
  }

  readonly isNetworkSource = isNetworkSource;

  readonly title = title;

  readonly Object = Object;

  handleWindowPointercancel() {
    this.drag = null;
    this.connection = null;
  }

  handleWindowBlur() {
    this.drag = null;
  }

  handleWindowClick(event: any) {
    if (!event.target.closest('.add-menu')) this.menuOpen = false;
  }

  handleWindowResize() {
    this.menuOpen = false;
  }

  handleWindowScroll() {
    this.menuOpen = false;
  }

  handleButtonClick(type: any) {
    this.menuOpen = false;
    this.onadd(type);
  }

  handlePathKeydown(event: KeyboardEvent, edge: { source: string; target: string }) {
    if (event.key === 'Enter') this.removeEdge(edge);
  }

  handleButtonClick1(event: any, node: any) {
    if (event.detail === 0) this.finishConnection(node.id);
  }

  handleButtonPointerdown(node: any) {
    this.connection = node.id;
  }

  handleButtonClick2(event: any, node: any) {
    if (event.detail === 0) this.connection = node.id;
  }
}
