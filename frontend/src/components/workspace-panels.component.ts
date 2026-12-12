import {
  AfterViewInit,
  Component,
  ElementRef,
  inject,
  Input,
  NgZone,
  OnDestroy,
  ViewChild,
} from '@angular/core';
import { DEFAULT_PANELS, clampSize, loadPanels, savePanels } from '../lib/panels.js';
import { ResizeHandleComponent } from './resize-handle.component';
import { NgTemplateOutlet } from '@angular/common';

@Component({
  selector: 'wb-workspace-panels',
  templateUrl: './workspace-panels.component.html',
  styleUrl: './workspace-panels.component.css',
  imports: [ResizeHandleComponent, NgTemplateOutlet],
  host: {
    '(window:resize)': 'measure()',
  },
})
export class WorkspacePanelsComponent implements AfterViewInit, OnDestroy {
  private readonly zone = inject(NgZone);

  @Input() editor: any;

  @Input() settings: any;

  @Input() activity: any;

  @Input() showSettings: any;

  @Input() activityOpen: any;

  @ViewChild('containerRef', { static: true }) private containerRef?: ElementRef<HTMLElement>;
  get container() {
    return this.containerRef?.nativeElement;
  }

  sizes = loadPanels();

  bounds = { width: 1000 };

  get stacked() {
    return this.bounds.width < 680;
  }

  get maxSettings() {
    return Math.max(240, Math.min(600, this.bounds.width - 332));
  }

  get settingsWidth() {
    return clampSize(this.sizes.settingsWidth, 240, this.maxSettings);
  }

  get activityHeight() {
    return clampSize(this.sizes.activityHeight, 160, 1000);
  }

  get canvasHeight() {
    return Math.max(180, Math.round(this.sizes.canvasHeight));
  }

  measure() {
    const rect = this.container?.getBoundingClientRect();
    if (rect?.width && rect.width !== this.bounds.width) this.bounds = { width: rect.width };
  }

  private cleanup?: () => void;
  ngAfterViewInit() {
    queueMicrotask(() => {
      this.cleanup = this.mount() || undefined;
    });
  }
  ngOnDestroy() {
    this.cleanup?.();
  }
  private mount(): void | (() => void) {
    this.measure();
    if (typeof ResizeObserver === 'undefined') return;
    const observer = new ResizeObserver(() => this.zone.run(() => this.measure()));
    observer.observe(this.container);
    return () => observer.disconnect();
  }

  resize(key: any, value: any) {
    this.sizes[key] = value;
    savePanels({
      settingsWidth: this.sizes.settingsWidth,
      activityHeight: this.sizes.activityHeight,
      canvasHeight: this.sizes.canvasHeight,
    });
  }

  readonly DEFAULT_PANELS = DEFAULT_PANELS;

  readonly clampSize = clampSize;

  readonly loadPanels = loadPanels;

  readonly savePanels = savePanels;

  handleResizeHandleResize = (value: any) => {
    return this.resize('settingsWidth', value);
  };

  handleResizeHandleReset = () => {
    return this.resize('settingsWidth', DEFAULT_PANELS.settingsWidth);
  };

  handleResizeHandleResize1 = (value: any) => {
    return this.resize('canvasHeight', value);
  };

  handleResizeHandleReset2 = () => {
    return this.resize('canvasHeight', DEFAULT_PANELS.canvasHeight);
  };

  handleResizeHandleResize3 = (value: any) => {
    return this.resize('activityHeight', value);
  };

  handleResizeHandleReset4 = () => {
    return this.resize('activityHeight', DEFAULT_PANELS.activityHeight);
  };
}
