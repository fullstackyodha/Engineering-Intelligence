import { Component, OnInit, inject } from '@angular/core';
import { FormBuilder, ReactiveFormsModule } from '@angular/forms';
import { WorkspaceStateService } from '../../core/services/workspace-state.service';
import { CodeBlockComponent } from '../../shared/components/code-block/code-block.component';
import { FormFieldComponent } from '../../shared/components/form-field/form-field.component';
import { StatusBadgeComponent } from '../../shared/components/status-badge/status-badge.component';
import { DecisionPackageService } from './decision-package.service';

@Component({
  selector: 'ei-decision-package-page',
  standalone: true,
  imports: [ReactiveFormsModule, FormFieldComponent, StatusBadgeComponent, CodeBlockComponent],
  templateUrl: './decision-package.page.html',
  styleUrl: './decision-package.page.css',
})
export class DecisionPackagePageComponent implements OnInit {
  readonly pkg = inject(DecisionPackageService);
  private readonly workspace = inject(WorkspaceStateService);
  private readonly fb = inject(FormBuilder);

  readonly form = this.fb.nonNullable.group({ analysis_id: '' });

  ngOnInit(): void {
    const id = this.workspace.effectiveAnalysisId();
    this.form.controls.analysis_id.setValue(id);
    void this.pkg.load(id);
  }

  load(): void {
    void this.pkg.load(this.form.controls.analysis_id.value);
  }

  asJson(value: unknown): string {
    return JSON.stringify(value ?? {}, null, 2);
  }
}
