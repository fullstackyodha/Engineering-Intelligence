import { Component, inject } from '@angular/core';
import { PolicyDocumentView } from '../../core/models/policy-document.model';
import { CodeBlockComponent } from '../../shared/components/code-block/code-block.component';
import { PolicyDocumentsService } from './policy-documents.service';
import { PolicyRequirementsEditorComponent } from './policy-requirements-editor.component';

@Component({
  selector: 'ei-policy-document-detail',
  standalone: true,
  imports: [CodeBlockComponent, PolicyRequirementsEditorComponent],
  templateUrl: './policy-document-detail.component.html',
  styleUrl: './policy-document-detail.component.css',
})
export class PolicyDocumentDetailComponent {
  readonly service = inject(PolicyDocumentsService);

  open(doc: PolicyDocumentView, inline: boolean): void {
    void this.service.openDocument(doc, inline);
  }
}
