import { Component, Input } from '@angular/core';

@Component({
  selector: 'wb-icon',
  templateUrl: './icon.component.html',
  styleUrl: './icon.component.css',
})
export class IconComponent {
  @Input() name: any;

  @Input() size: any = 18;
}
