import { Component, inject, Input, NgZone, OnDestroy, OnInit } from '@angular/core';
import { clampSize } from '../lib/panels.js';

@Component({
  selector: 'wb-resize-handle',
  templateUrl: './resize-handle.component.html',
  styleUrl: './resize-handle.component.css',
  host: {
    '(window:pointercancel)': 'handleWindowPointercancel()',
    '(window:blur)': 'handleWindowBlur()',
  },
})
export class ResizeHandleComponent implements OnInit, OnDestroy {
  @Input() orientation: any;

  @Input() label: any;

  @Input() value: any;

  @Input() min: any;

  @Input() max: any = Infinity;

  @Input() reverse: any = false;

  @Input() onresize: any;

  @Input() onreset: any;

  private readonly zone = inject(NgZone);
  private readonly listeners = new AbortController();

  drag: { position: number; scroll: number; value: number } | null = null;

  ngOnInit(): void {
    this.zone.runOutsideAngular(() => {
      const signal = this.listeners.signal;
      window.addEventListener(
        'pointermove',
        (event) => {
          if (this.drag) this.zone.run(() => this.move(event));
        },
        { signal },
      );
      window.addEventListener(
        'pointerup',
        (event) => {
          if (this.drag) this.zone.run(() => this.handleWindowPointerup(event));
        },
        { signal },
      );
    });
  }

  ngOnDestroy(): void {
    this.listeners.abort();
  }

  get accessibleMax() {
    return Number.isFinite(this.max) ? this.max : this.value + 1000;
  }

  position(event: PointerEvent) {
    return this.orientation === 'vertical' ? event.clientX : event.clientY;
  }

  pageScroll() {
    return this.orientation === 'vertical' ? window.scrollX : window.scrollY;
  }

  start(event: PointerEvent) {
    if (event.button !== 0) return;
    event.preventDefault();
    this.drag = { position: this.position(event), scroll: this.pageScroll(), value: this.value };
    (event.currentTarget as HTMLElement).setPointerCapture?.(event.pointerId);
  }

  move(event: PointerEvent) {
    if (!this.drag) return;
    const delta =
      (this.position(event) - this.drag.position + this.pageScroll() - this.drag.scroll) *
      (this.reverse ? -1 : 1);
    this.onresize(clampSize(this.drag.value + delta, this.min, this.max));
  }

  keydown(event: any) {
    const decrease = this.orientation === 'vertical' ? 'ArrowLeft' : 'ArrowUp';
    const increase = this.orientation === 'vertical' ? 'ArrowRight' : 'ArrowDown';
    let next;
    if (event.key === decrease) next = this.value + (this.reverse ? 16 : -16);
    else if (event.key === increase) next = this.value + (this.reverse ? -16 : 16);
    else if (event.key === 'Home') next = this.min;
    else if (event.key === 'End') next = this.accessibleMax;
    else if (event.key === 'Escape') {
      this.drag = null;
      return;
    } else return;
    event.preventDefault();
    this.onresize(clampSize(next, this.min, this.max));
  }

  readonly Boolean = Boolean;

  handleWindowPointerup(event: PointerEvent) {
    this.move(event);
    this.drag = null;
  }

  handleWindowPointercancel() {
    this.drag = null;
  }

  handleWindowBlur() {
    this.drag = null;
  }
}
