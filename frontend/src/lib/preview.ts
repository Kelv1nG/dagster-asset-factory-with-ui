/** Restart a debounced request only when the inputs that affect it change. */
export class PreviewInputs {
  private previous?: string;
  private cleanup?: () => void;

  update(inputs: unknown[], start: () => void | (() => void)): void {
    const key = JSON.stringify(inputs);
    if (this.previous === key) return;
    this.previous = key;
    this.cleanup?.();
    this.cleanup = start() || undefined;
  }

  destroy(): void {
    this.cleanup?.();
  }
}
