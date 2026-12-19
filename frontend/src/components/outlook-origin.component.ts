import { Component, Input } from '@angular/core';

@Component({
  selector: 'wb-outlook-origin',
  template: `
    @if (file?.source_origin) {
      <details class="file-note">
        <summary>Retrieved from: {{ origin }}{{ file.cached ? ' (cached)' : '' }}</summary>
        @if (file.published_at) { <div>Retrieved at: {{ date(file.published_at / 1_000_000) }}</div> }
        @if (file.source_origin === 'network_fallback') { <div>No matching Outlook email</div> }
        @if (file.email_received_at) { <div>Email received: {{ date(file.email_received_at) }}</div> }
        @if (file.email_archive_path) { <div>Saved message: <code>{{ file.email_archive_path }}</code></div> }
      </details>
    }
  `,
  styles: [`code { overflow-wrap: anywhere; }`],
})
export class OutlookOriginComponent {
  @Input() file: any;

  get origin() {
    if (this.file.source_origin === 'outlook') return 'Outlook email';
    if (this.file.source_origin === 'manual_msg') return 'Manual MSG';
    return this.file.fallback_location === 'sources' ? 'Sources fallback' : 'Network fallback';
  }

  date(value: string | number) { return new Date(value).toLocaleString(); }
}
