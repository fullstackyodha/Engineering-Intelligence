import { Component, OnInit, inject } from '@angular/core';
import { PolicyDocumentDetailComponent } from './policy-document-detail.component';
import { PolicyDocumentLibraryComponent } from './policy-document-library.component';
import { PolicyDocumentsService } from './policy-documents.service';
import { PolicyUploadFormComponent } from './policy-upload-form.component';

@Component({
  selector: 'ei-policy-documents-page',
  standalone: true,
  imports: [PolicyUploadFormComponent, PolicyDocumentLibraryComponent, PolicyDocumentDetailComponent],
  templateUrl: './policy-documents.page.html',
})
export class PolicyDocumentsPageComponent implements OnInit {
  readonly service = inject(PolicyDocumentsService);

  ngOnInit(): void {
    void this.service.loadDocuments();
  }
}
