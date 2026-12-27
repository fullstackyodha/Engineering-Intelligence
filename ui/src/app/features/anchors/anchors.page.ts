import { Component, OnInit, inject } from '@angular/core';
import { FormBuilder, ReactiveFormsModule } from '@angular/forms';
import { SessionService } from '../../core/services/session.service';
import { WorkspaceStateService } from '../../core/services/workspace-state.service';
import { EmptyStateComponent } from '../../shared/components/empty-state/empty-state.component';
import { FormFieldComponent } from '../../shared/components/form-field/form-field.component';
import { StatusBadgeComponent } from '../../shared/components/status-badge/status-badge.component';
import { AnchorsService } from './anchors.service';

@Component({
  selector: 'ei-anchors-page',
  standalone: true,
  imports: [ReactiveFormsModule, FormFieldComponent, StatusBadgeComponent, EmptyStateComponent],
  templateUrl: './anchors.page.html',
  styleUrl: './anchors.page.css',
})
export class AnchorsPageComponent implements OnInit {
  readonly anchors = inject(AnchorsService);
  private readonly session = inject(SessionService);
  private readonly workspace = inject(WorkspaceStateService);
  private readonly fb = inject(FormBuilder);

  readonly form = this.fb.nonNullable.group({
    workspaceFingerprint: '',
    analysis_id: '',
    file_path: '',
    preferredOnly: true,
  });

  ngOnInit(): void {
    const cfg = this.session.config();
    this.form.patchValue({
      workspaceFingerprint: cfg.workspaceFingerprint,
      analysis_id: this.workspace.effectiveAnalysisId(),
      preferredOnly: cfg.preferredOnly,
    });
    void this.loadAnchors();
  }

  loadAnchors(): void {
    const value = this.form.getRawValue();
    this.session.update({
      workspaceFingerprint: value.workspaceFingerprint,
      preferredOnly: value.preferredOnly,
    });
    void this.anchors.load({
      workspaceFingerprint: value.workspaceFingerprint,
      analysisId: value.analysis_id,
      filePath: value.file_path,
      preferredOnly: value.preferredOnly,
    });
  }
}
