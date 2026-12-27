import { Component, OnInit, inject } from '@angular/core';
import { JsonPipe } from '@angular/common';
import { FormBuilder, ReactiveFormsModule } from '@angular/forms';
import { FormFieldComponent } from '../../shared/components/form-field/form-field.component';
import { WorkspaceStateService } from '../../core/services/workspace-state.service';
import { CopilotService } from './copilot.service';

@Component({
  selector: 'ei-copilot-page',
  standalone: true,
  imports: [ReactiveFormsModule, JsonPipe, FormFieldComponent],
  templateUrl: './copilot.page.html',
  styleUrl: './copilot.page.css',
})
export class CopilotPageComponent implements OnInit {
  readonly copilot = inject(CopilotService);
  private readonly workspace = inject(WorkspaceStateService);
  private readonly fb = inject(FormBuilder);

  readonly form = this.fb.nonNullable.group({
    analysis_id: '',
    question: 'Why is ORG-NET-01 failing and what evidence is missing?',
  });

  ngOnInit(): void {
    if (!this.form.controls.analysis_id.value) {
      this.form.controls.analysis_id.setValue(this.workspace.effectiveAnalysisId());
    }
  }

  ask(): void {
    void this.copilot.ask(this.form.getRawValue());
  }
}
