import {
  AfterViewInit,
  ChangeDetectorRef,
  Component,
  DoCheck,
  ElementRef,
  inject,
  Input,
  NgZone,
  OnChanges,
  OnDestroy,
  OnInit,
  output,
  SimpleChanges,
  ViewChild,
} from '@angular/core';
import {
  OUTLOOK_APPEARANCE, ATTACHMENT_APPEARANCE, NODE_WIDTH, attachmentFilename,
  isNetworkSource, nodesFor, edgesFor, layoutFor, stageBands, dependencyPath,
} from '../lib/graph.mjs';
import { groupedChoices, nodeAppearance } from '../lib/addons.mjs';
import { sourceFilename } from '../lib/settings.js';
import { title } from '../lib/api.js';
import { WorkbenchIssue } from '../lib/issues';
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
export class WorkflowCanvasComponent implements OnChanges, DoCheck, OnInit, AfterViewInit, OnDestroy {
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
  @Input() issues = new Map<string, WorkbenchIssue>();
  @Input() checkResults: any = {};
  @Input() inferredCheckInputs: Record<string, string[]> = {};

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
  private clickedNode = '';

  get showSelectionHint() {
    return !this.busy && (this.selectedAssetIds.length === 1 ||
      (this.selectedAssetIds.length === 0 && !!this.clickedNode && this.clickedNode === this.selected));
  }

  ngOnChanges(changes: SimpleChanges) {
    // Opening a report automatically focuses a node. Only a user action warrants the hint.
    if (changes['config'] || changes['selectedAssetIds']) this.clickedNode = '';
  }

  get comparisonInputs(): string[] {
    if (!this.focusedChecks || this.focusedChecks !== this.selected) return [];
    const rules = Object.keys(this.config.checks?.[this.selected] || {});
    const inputs = rules.flatMap(name => this.inferredCheckInputs[this.selected + ':' + name] || []);
    return [...new Set<string>(inputs)].filter(id => this.config.steps[id]);
  }

  comparisonPath(input: string) {
    const from = this.positions[input], to = this.positions[this.selected];
    if (!from || !to) return '';
    const left = from.x < to.x;
    const x = from.x + (left ? NODE_WIDTH : 0), end = to.x + (left ? 0 : NODE_WIDTH);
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
  pan: { pointerId: number; left: number; top: number } | null = null;
  // Leave space to grab the graph in either direction, even at its origin.
  readonly gutter = 240;
  readonly minZoom = 40;
  readonly maxZoom = 200;
  zoom = 100;
  get scale() { return this.zoom / 100; }

  @ViewChild('canvasScrollRef', { static: true }) private canvasScrollRef?: ElementRef<HTMLElement>;
  @ViewChild('stageStrip') private stageStrip?: ElementRef<HTMLElement>;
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
  private readonly changeDetector = inject(ChangeDetectorRef);
  private readonly listeners = new AbortController();
  private geometryKey = '';

  nodes: ReturnType<typeof nodesFor> = [];
  edges: { source: string; target: string; path: string }[] = [];
  positions: Record<string, { x: number; y: number }> = {};
  bands: ReturnType<typeof stageBands> = [];
  readonly nodeWidth = NODE_WIDTH;
  width = 650;
  height = 600;

  ngOnInit(): void {
    this.zone.runOutsideAngular(() => {
      const signal = this.listeners.signal;
      window.addEventListener(
        'pointermove',
        (event) => {
          if (this.pan) this.movePan(event);
          else if (this.drag && !this.busy) this.zone.run(() => this.move(event));
        },
        { signal },
      );
      window.addEventListener(
        'pointerup',
        (event) => {
          if (this.pan || this.drag || this.connection) this.zone.run(() => this.release(event));
        },
        { signal },
      );
    });
  }

  ngAfterViewInit() {
    this.resetView();
  }

  resetView() {
    this.zoom = 100;
    this.canvasScroll.scrollLeft = this.gutter;
    // Start the first row below the floating controls without moving saved nodes.
    this.canvasScroll.scrollTop = this.gutter - 40;
  }

  zoomBy(step: number) {
    const viewport = this.canvasScroll;
    const next = Math.min(this.maxZoom, Math.max(this.minZoom, this.zoom + step));
    if (next === this.zoom || this.drag || this.pan) return;
    // Keep the viewport center anchored until the whole graph fits on an axis.
    const offset = (scroll: number, size: number, extent: number) => {
      const scaled = extent * next / 100;
      if (scaled <= size) return this.gutter + (scaled - size) / 2;
      return this.gutter + (scroll - this.gutter + size / 2) * next / this.zoom - size / 2;
    };
    const visibleHeight = viewport.clientHeight - (this.stageStrip?.nativeElement.offsetHeight ?? 0);
    // Exclude the spare drawing space below the last row, but include checks.
    const bottom = Math.max(0, ...this.nodes.map(({ id }) =>
      this.positions[id].y + (this.checkSummary(id) ? 140 : 108) + 24));
    const left = offset(viewport.scrollLeft, viewport.clientWidth, this.width);
    const top = offset(viewport.scrollTop, visibleHeight, bottom);
    this.zoom = next;
    // Update the scroll bounds before the browser clamps the new offsets.
    this.changeDetector.detectChanges();
    viewport.scrollLeft = left;
    viewport.scrollTop = top;
  }

  startPan(event: PointerEvent) {
    if (event.button !== 0 || this.pan || this.drag || this.connection ||
        (event.target as Element).closest('.node, .edge')) return;
    event.preventDefault();
    (event.currentTarget as HTMLElement).setPointerCapture?.(event.pointerId);
    this.pan = {
      pointerId: event.pointerId,
      left: this.canvasScroll.scrollLeft + event.clientX,
      top: this.canvasScroll.scrollTop + event.clientY,
    };
  }

  movePan(event: PointerEvent) {
    if (!this.pan || event.pointerId !== this.pan.pointerId) return;
    this.canvasScroll.scrollLeft = this.pan.left - event.clientX;
    this.canvasScroll.scrollTop = this.pan.top - event.clientY;
  }

  ngOnDestroy(): void {
    this.listeners.abort();
  }

  ngDoCheck(): void {
    // Draft settings and positions can be edited in place. Reuse geometry
    // while polling run status or editing fields that do not affect layout.
    if (this.focusedChecks !== this.selected) this.focusedChecks = '';
    this.nodes = nodesFor(this.config);
    const edges = edgesFor(this.config);
    const key = JSON.stringify([this.nodes.map(({ id, type }) => [id, type]), edges, this.layout]);
    if (key === this.geometryKey) return;
    this.geometryKey = key;
    this.positions = layoutFor(this.config, this.layout);
    this.edges = edges.map(edge => ({ ...edge, path: dependencyPath(edge, this.positions) }));
    this.bands = stageBands(this.nodes, this.positions);
    this.width = Math.max(0, ...Object.values(this.positions).map(({ x }) => x + NODE_WIDTH + 30));
    this.height = Math.max(600, ...Object.values(this.positions).map(({ y }) => y + 320));
  }

  nodeClick(event: MouseEvent, id: string) {
    const target = event.target as Element;
    if (target.closest('.port')) return;
    if (event.ctrlKey || event.metaKey) {
      if (!this.busy) this.toggleAsset.emit(id);
    } else if (target.closest('.node-select')) {
      this.clickedNode = id;
      this.onselect(id);
    }
  }

  toggleWithSpace(event: Event, id: string) {
    // Suppress the button's default click so Space leaves Settings unchanged.
    event.preventDefault();
    if (!this.busy && !(event as KeyboardEvent).repeat) this.toggleAsset.emit(id);
  }

  startDrag(event: PointerEvent, node: { id: string }) {
    if (event.ctrlKey || event.metaKey || this.pan) return;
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
      x: Math.max(15, this.drag.original.x + dx / this.scale),
      y: Math.max(15, this.drag.original.y + dy / this.scale),
    }, this.positions);
  }

  finishConnection(target: any) {
    if (!this.connection || this.busy) return;
    this.onconnect(this.connection, target);
    this.connection = null;
  }

  release(event: PointerEvent) {
    if (this.pan) {
      if (event.pointerId === this.pan.pointerId) {
        this.movePan(event);
        this.pan = null;
      }
      return;
    }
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
      this.pan = null;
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
      right: `${Math.max(8, Math.min(window.innerWidth - rect.right, window.innerWidth - 248))}px`,
      maxHeight: `${Math.max(0, placeAbove ? above : below)}px`,
    };
    this.menuOpen = true;
  }

  subtitle(node: any) {
    const settings = node.settings;
    if (settings.outlook) return settings.outlook.folder || OUTLOOK_APPEARANCE.label;
    if (settings.attachment) return attachmentFilename(settings.attachment) || ATTACHMENT_APPEARANCE.label;
    if (node.type === 'source') return sourceFilename(node, this.addons);
    return (
      settings.target_table ||
      settings.dbt_model ||
      settings.output_filename ||
      settings.path ||
      nodeAppearance(node, this.addons).label
    );
  }

  nodeAppearance(node: any) {
    return nodeAppearance(node, this.addons);
  }

  cardLabel(node: any, appearance: any) {
    if (node.type === 'excel_table' && node.settings.individual_values != null) return 'Excel values';
    if (node.type === 'dbt_table' && node.settings.expected_output === 'single_row') return 'SQL · Single row';
    return appearance.card || appearance.label;
  }

  get choiceGroups() {
    return groupedChoices(this.addons);
  }

  readonly isNetworkSource = isNetworkSource;

  readonly title = title;

  handleWindowPointercancel() {
    this.pan = null;
    this.drag = null;
    this.connection = null;
  }

  handleWindowBlur() {
    this.pan = null;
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
