import { Component, Input } from '@angular/core';
import { canOpenReport, compatibilityLabel } from '../lib/workbench.js';
import { title } from '../lib/api.js';
import { IconComponent } from './icon.component';

@Component({
  selector: 'wb-sidebar',
  templateUrl: './sidebar.component.html',
  styleUrl: './sidebar.component.css',
  imports: [IconComponent],
})
export class SidebarComponent {
  @Input() workspace: any;

  @Input() reportId: any;

  @Input() reportLocation: any;

  @Input() view: any;

  @Input() busy: any;

  @Input() createBusy: any;

  @Input() working: any;

  @Input() theme: any;

  @Input() onreport: any;

  @Input() onview: any;

  @Input() oncreate: any;

  @Input() onduplicate: any;

  @Input() ontheme: any;

  @Input() onfolders: any;

  @Input() onexecution: () => void;

  get reportView() {
    return ['workflow', 'assets', 'runs'].includes(this.view);
  }

  readonly title = title;
  readonly canOpenReport = canOpenReport;
  readonly compatibilityLabel = compatibilityLabel;
}
