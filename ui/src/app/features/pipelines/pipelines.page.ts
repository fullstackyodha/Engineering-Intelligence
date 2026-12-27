import { Component, OnInit, inject } from '@angular/core';
import { FormBuilder, ReactiveFormsModule } from '@angular/forms';
import { WorkspaceStateService } from '../../core/services/workspace-state.service';
import { FormFieldComponent } from '../../shared/components/form-field/form-field.component';
import { PipelinesService } from './pipelines.service';

@Component({
  selector: 'ei-pipelines-page',
  standalone: true,
  imports: [ReactiveFormsModule, FormFieldComponent],
  templateUrl: './pipelines.page.html',
  styleUrl: './pipelines.page.css',
})
export class PipelinesPageComponent implements OnInit {
  readonly pipelines = inject(PipelinesService);
  private readonly workspace = inject(WorkspaceStateService);
  private readonly fb = inject(FormBuilder);

  readonly form = this.fb.nonNullable.group({
    analysis_id: '',
    repository: 'acme/infra',
  });

  ngOnInit(): void {
    if (!this.form.controls.analysis_id.value) {
      this.form.controls.analysis_id.setValue(this.workspace.effectiveAnalysisId());
    }
  }

  generate(): void {
    void this.pipelines.generate(this.form.getRawValue());
  }
}
