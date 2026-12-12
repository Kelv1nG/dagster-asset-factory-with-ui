import { AfterViewInit, Directive, ElementRef, Input, OnChanges, OnDestroy } from '@angular/core';
import { stopBodyMode } from './lib/settings.js';

@Directive({ selector: '[focusHeading]' })
export class FocusHeadingDirective implements AfterViewInit {
  constructor(private readonly element: ElementRef<HTMLElement>) {}

  ngAfterViewInit(): void {
    this.element.nativeElement.focus({ preventScroll: true });
  }
}

const bodyDisclosures = new WeakMap<object, boolean>();

@Directive({ selector: 'details[bodyDisclosure]' })
export class BodyDisclosureDirective implements OnChanges, OnDestroy {
  @Input() bodyDisclosure!: object;
  private readonly remember = () => {
    bodyDisclosures.set(this.bodyDisclosure, this.element.nativeElement.open);
  };

  constructor(private readonly element: ElementRef<HTMLDetailsElement>) {
    element.nativeElement.addEventListener('toggle', this.remember);
  }

  ngOnChanges(): void {
    this.element.nativeElement.open =
      bodyDisclosures.get(this.bodyDisclosure) ?? stopBodyMode(this.bodyDisclosure) !== 'default';
  }

  ngOnDestroy(): void {
    this.element.nativeElement.removeEventListener('toggle', this.remember);
  }
}

@Directive({ selector: 'details[revealInvalidDraft]' })
export class RevealInvalidDraftDirective implements OnChanges {
  @Input() revealInvalidDraft = false;

  constructor(private readonly element: ElementRef<HTMLDetailsElement>) {}

  ngOnChanges(): void {
    if (this.revealInvalidDraft) this.element.nativeElement.open = true;
  }
}

@Directive({ selector: 'textarea[fitColumns]' })
export class FitColumnsDirective implements AfterViewInit, OnChanges, OnDestroy {
  @Input() fitColumns: unknown;
  private cleanup?: () => void;
  private readonly schedule = () => queueMicrotask(() => this.resize());

  constructor(private readonly element: ElementRef<HTMLTextAreaElement>) {}

  private resize(): void {
    const element = this.element.nativeElement;
    if (!element.isConnected || element.dataset['field'] !== 'columns') return;
    const view = element.ownerDocument.defaultView!;
    const content = element.closest<HTMLElement>('.inspector-content');
    const extraction = element.closest('details');
    if (extraction && !extraction.open) return;

    const style = view.getComputedStyle(element);
    const borders = parseFloat(style.borderTopWidth) + parseFloat(style.borderBottomWidth);
    element.style.height = 'auto';
    const naturalHeight = element.scrollHeight + (borders || 0);
    element.style.height = naturalHeight + 'px';

    const lastChild = content?.lastElementChild;
    if (!content || !lastChild) return;
    const padding = parseFloat(view.getComputedStyle(content).paddingBottom) || 0;
    const margin = parseFloat(view.getComputedStyle(lastChild).marginBottom) || 0;
    const usedHeight =
      lastChild.getBoundingClientRect().bottom -
      content.getBoundingClientRect().top +
      content.scrollTop +
      padding +
      margin;
    const spareHeight = Math.max(0, Math.floor(content.clientHeight - usedHeight));
    if (spareHeight) element.style.height = naturalHeight + spareHeight + 'px';
  }

  ngAfterViewInit(): void {
    const element = this.element.nativeElement;
    if (element.dataset['field'] !== 'columns') return;
    const view = element.ownerDocument.defaultView!;
    const content = element.closest('.inspector-content');
    let observedSize = '';
    const observer =
      typeof ResizeObserver === 'function'
        ? new ResizeObserver(([entry]) => {
            const size = entry.contentRect.width + ':' + entry.contentRect.height;
            if (size === observedSize) return;
            observedSize = size;
            this.schedule();
          })
        : undefined;
    const container = content ?? element.parentElement;
    if (container) observer?.observe(container);
    element.addEventListener('input', this.schedule);
    content?.addEventListener('toggle', this.schedule, true);
    view.addEventListener('resize', this.schedule);
    this.schedule();
    this.cleanup = () => {
      observer?.disconnect();
      element.removeEventListener('input', this.schedule);
      content?.removeEventListener('toggle', this.schedule, true);
      view.removeEventListener('resize', this.schedule);
    };
  }

  ngOnChanges(): void {
    this.schedule();
  }
  ngOnDestroy(): void {
    this.cleanup?.();
  }
}
