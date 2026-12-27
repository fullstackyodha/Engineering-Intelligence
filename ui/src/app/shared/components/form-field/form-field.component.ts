import { Component, input } from '@angular/core';

@Component({
  selector: 'ei-form-field',
  standalone: true,
  templateUrl: './form-field.component.html',
  styleUrl: './form-field.component.css',
})
export class FormFieldComponent {
  readonly label = input.required<string>();
  readonly forId = input<string>('');
  readonly hint = input('');
}
