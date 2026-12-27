import { Component, inject } from '@angular/core';
import { FormBuilder, ReactiveFormsModule } from '@angular/forms';
import { PolicyScopeType, PolicyUploadForm } from '../../core/models/policy-document.model';
import { SessionService } from '../../core/services/session.service';
import { CodeBlockComponent } from '../../shared/components/code-block/code-block.component';
import { FormFieldComponent } from '../../shared/components/form-field/form-field.component';
import { PolicyDocumentsService } from './policy-documents.service';

@Component({
  selector: 'ei-policy-upload-form',
  standalone: true,
  imports: [ReactiveFormsModule, FormFieldComponent, CodeBlockComponent],
  templateUrl: './policy-upload-form.component.html',
  styleUrl: './policy-upload-form.component.css',
})
export class PolicyUploadFormComponent {
  readonly service = inject(PolicyDocumentsService);
  private readonly session = inject(SessionService);
  private readonly fb = inject(FormBuilder);

  readonly form = this.fb.nonNullable.group({
    policy_key: 'ORG-BASELINE',
    version: '',
    scope_type: this.fb.nonNullable.control<PolicyScopeType>('ORG'),
    scope_key: 'demo-org',
    change_summary: '',
  });

  onFileSelected(event: Event): void {
    const input = event.target as HTMLInputElement;
    this.service.setFile(input.files?.item(0) || null);
  }

  submit(): void {
    const body: PolicyUploadForm = this.form.getRawValue();
    void this.service.upload(body, this.session.config().organizationId);
  }

  formatResult(): string {
    return JSON.stringify(this.service.uploadResult(), null, 2);
  }
}
