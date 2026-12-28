import { AfterViewInit, Component, ElementRef, Input, OnDestroy, ViewChild } from '@angular/core';
import { stepAppearance } from '../lib/addons.mjs';
import { API_CHOICE, ATTACHMENT_CHOICE, OUTLOOK_CHOICE } from '../lib/graph.mjs';
import { PERIOD_TYPES } from '../lib/periods.mjs';
import { IconComponent } from './icon.component';
import { FormsModule } from '@angular/forms';
import { templateDestinationError } from '../lib/settings.js';

const NODE_NAME_HINTS = new Map([
  ['source', 'source_workbook'],
  [OUTLOOK_CHOICE, 'source_email'],
  [ATTACHMENT_CHOICE, 'attachment'],
  ['excel_table', 'raw_data'],
  ['email_table', 'email_data'],
  [API_CHOICE, 'source_api'],
  ['json_table', 'json_data'],
  ['dbt_table', 'transformed_data'],
  ['excel_report', 'output_report'],
]);

@Component({
  selector: 'wb-name-dialog',
  templateUrl: './name-dialog.component.html',
  styleUrl: './name-dialog.component.css',
  imports: [IconComponent, FormsModule],
})
export class NameDialogComponent implements AfterViewInit, OnDestroy {
  @Input() request: any;

  @Input() addons: any[] = [];

  @Input() reportId: any;

  @Input() existingNames: any;

  @Input() existingModelNames: any = [];

  @Input() reportNames: any = [];

  @Input() sharedAvailable: any = false;

  @Input() onsubmit: any;

  @Input() oncancel: any;

  @ViewChild('dialogRef', { static: true }) private dialogRef?: ElementRef<HTMLDialogElement>;
  get dialog() {
    return this.dialogRef?.nativeElement;
  }

  name = '';

  @ViewChild('nameInputRef', { static: true }) private nameInputRef?: ElementRef<HTMLInputElement>;
  get nameInput() {
    return this.nameInputRef?.nativeElement;
  }

  destination = 'local';
  periodType = 'monthly';
  readonly periodTypes = PERIOD_TYPES;

  get duplicate() {
    return this.request.action === 'copy';
  }

  get creating() {
    return this.request.action === 'create';
  }

  get renaming() {
    return this.request.action === 'rename';
  }

  get reportAction() {
    return this.duplicate || this.creating;
  }

  get templateConflict(): string {
    return this.request.affectedReports?.length && this.name.trim() !== this.request.initialName
      ? templateDestinationError(this.name.trim(), this.request.destination)
      : '';
  }

  get namePlaceholder() {
    return this.reportAction ? 'my_report' : NODE_NAME_HINTS.get(this.request.type) ?? 'my_node';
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
    this.name = this.request.initialName || (this.duplicate ? `${this.reportId}_copy` : '');
    this.destination = this.request.location || 'local';
    this.dialog.showModal();
    this.nameInput.focus();
  }

  submit(event: any) {
    event.preventDefault();
    if (this.templateConflict) return;
    const names = this.reportAction
      ? this.reportNames
          .filter((report) => (report.location || 'local') === this.destination)
          .map((report) => report.id)
      : this.existingNames;
    if (names.some((existing) => existing.toLowerCase() === this.name.trim().toLowerCase())) {
      this.nameInput.setCustomValidity('Choose a name that is not already used.');
      this.nameInput.reportValidity();
      return;
    }
    if (
      this.request.action === 'add' &&
      this.request.type === 'dbt_table' &&
      this.existingModelNames.some((existing) => existing.toLowerCase() === this.name.trim().toLowerCase())
    ) {
      this.nameInput.setCustomValidity('A SQL model already uses this name. Choose another asset name.');
      this.nameInput.reportValidity();
      return;
    }
    this.onsubmit(this.name.trim(), this.destination, this.periodType);
  }

  label(type: string): string { return stepAppearance(type, this.addons).label; }

  handleNameDialogCancel(event: any) {
    event.preventDefault();
    this.oncancel();
  }
}
