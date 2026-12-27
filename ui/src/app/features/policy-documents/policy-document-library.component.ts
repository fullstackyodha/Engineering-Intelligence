import { Component, OnInit, inject } from '@angular/core';
import { FormBuilder, ReactiveFormsModule } from '@angular/forms';
import { PolicyDocumentFilter, PolicyDocumentView, PolicyScopeType } from '../../core/models/policy-document.model';
import { EmptyStateComponent } from '../../shared/components/empty-state/empty-state.component';
import { FormFieldComponent } from '../../shared/components/form-field/form-field.component';
import { StatusBadgeComponent } from '../../shared/components/status-badge/status-badge.component';
import { SessionService } from '../../core/services/session.service';
import { PolicyDocumentsService } from './policy-documents.service';

@Component({
  selector: 'ei-policy-document-library',
  standalone: true,
  imports: [ReactiveFormsModule, FormFieldComponent, StatusBadgeComponent, EmptyStateComponent],
  templateUrl: './policy-document-library.component.html',
  styleUrl: './policy-document-library.component.css',
})
export class PolicyDocumentLibraryComponent implements OnInit {
  readonly service = inject(PolicyDocumentsService);
  readonly session = inject(SessionService);
  private readonly fb = inject(FormBuilder);

  readonly form = this.fb.nonNullable.group({
    scope_type: this.fb.nonNullable.control<'' | PolicyScopeType>(''),
    policy_key: '',
  });

  ngOnInit(): void {
    const filter = this.service.filter();
    this.form.patchValue(filter);
  }

  refresh(): void {
    const filter: PolicyDocumentFilter = this.form.getRawValue();
    this.service.setFilter(filter);
    void this.service.loadDocuments();
  }

  view(doc: PolicyDocumentView): void {
    void this.service.viewDocument(doc);
  }

  open(doc: PolicyDocumentView, inline: boolean): void {
    void this.service.openDocument(doc, inline);
  }
}
