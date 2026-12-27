import { Component, input } from '@angular/core';

@Component({
  selector: 'ei-code-block',
  standalone: true,
  templateUrl: './code-block.component.html',
  styleUrl: './code-block.component.css',
})
export class CodeBlockComponent {
  readonly content = input('');
}
