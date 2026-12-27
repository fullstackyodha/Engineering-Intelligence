import { Component, input, inject } from '@angular/core';
import { PolicyDocumentView } from '../../core/models/policy-document.model';
import { PolicyDocumentsService } from './policy-documents.service';

@Component({
  selector: 'ei-policy-requirements-editor',
  standalone: true,
  templateUrl: './policy-requirements-editor.component.html',
  styleUrl: './policy-requirements-editor.component.css',
})
export class PolicyRequirementsEditorComponent {
  readonly doc = input.required<PolicyDocumentView>();
  readonly service = inject(PolicyDocumentsService);

  onJsonInput(event: Event): void {
    this.service.setRequirementsJson((event.target as HTMLTextAreaElement).value);
  }

  publish(): void {
    void this.service.publishRequirements(this.doc());
  }

  approve(): void {
    void this.service.approveVersion(this.doc());
  }

  loadCurrent(): void {
    void this.service.loadRequirements(this.doc());
  }
}
