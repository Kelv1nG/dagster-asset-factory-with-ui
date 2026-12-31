import { AfterViewInit, Component, ElementRef, EventEmitter, Input, OnInit, Output, ViewChild } from '@angular/core';
import { FormsModule } from '@angular/forms';

interface ExecutionSettings {
  max_concurrent_runs: number;
  max_concurrent_outlook: number;
}

@Component({
  selector: 'wb-execution-settings',
  imports: [FormsModule],
  templateUrl: './execution-settings.component.html',
  styleUrl: './report-folders.component.css',
  styles: [':host { display: contents }'],
})
export class ExecutionSettingsComponent implements OnInit, AfterViewInit {
  @Input({ required: true }) settings: ExecutionSettings;
  @Input() busy = false;
  @Input() error = '';
  @Output() save = new EventEmitter<ExecutionSettings>();
  @Output() dismiss = new EventEmitter<void>();
  @ViewChild('dialog') dialog: ElementRef<HTMLDialogElement>;
  draft: ExecutionSettings;

  ngOnInit() {
    this.draft = { ...this.settings };
  }

  ngAfterViewInit() {
    this.dialog.nativeElement.showModal();
  }

  valid(value: number) {
    return Number.isInteger(value) && value >= 1 && value <= 8;
  }

  get validLimits() {
    return this.valid(this.draft.max_concurrent_runs) && this.valid(this.draft.max_concurrent_outlook);
  }

  submit() {
    if (!this.busy && this.validLimits) this.save.emit({ ...this.draft });
  }

  cancel(event: Event) {
    event.preventDefault();
    if (!this.busy) this.dismiss.emit();
  }
}
