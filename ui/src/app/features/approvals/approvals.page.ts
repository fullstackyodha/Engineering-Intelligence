import { Component, OnInit, inject } from '@angular/core';
import { JsonPipe } from '@angular/common';
import { FormBuilder, ReactiveFormsModule } from '@angular/forms';
import { WorkspaceStateService } from '../../core/services/workspace-state.service';
import { FormFieldComponent } from '../../shared/components/form-field/form-field.component';
import { ApprovalsService } from './approvals.service';

@Component({
  selector: 'ei-approvals-page',
  standalone: true,
  imports: [ReactiveFormsModule, JsonPipe, FormFieldComponent],
  templateUrl: './approvals.page.html',
  styleUrl: './approvals.page.css',
})
export class ApprovalsPageComponent implements OnInit {
  readonly approvals = inject(ApprovalsService);
  private readonly workspace = inject(WorkspaceStateService);
  private readonly fb = inject(FormBuilder);

  readonly approvalForm = this.fb.nonNullable.group({
    analysis_id: '',
    option_id: '',
    plan_fingerprint: '',
    reason: 'Reviewed by engineering approver',
  });

  readonly executionForm = this.fb.nonNullable.group({
    approval_id: '',
    mode: this.fb.nonNullable.control<'PR' | 'APPLY'>('PR'),
  });

  ngOnInit(): void {
    if (!this.approvalForm.controls.analysis_id.value) {
      this.approvalForm.controls.analysis_id.setValue(this.workspace.effectiveAnalysisId());
    }
    if (!this.approvalForm.controls.option_id.value) {
      this.approvalForm.controls.option_id.setValue(this.workspace.preferredOptionId());
    }
  }

  async approveOption(): Promise<void> {
    const res = await this.approvals.approve(this.approvalForm.getRawValue());
    if (res) {
      this.executionForm.controls.approval_id.setValue(res.id);
    }
  }

  executeApproval(): void {
    void this.approvals.execute(this.executionForm.getRawValue());
  }
}
