import { Component, inject } from '@angular/core';
import { JsonPipe } from '@angular/common';
import { FormBuilder, ReactiveFormsModule } from '@angular/forms';
import { Router } from '@angular/router';
import { SessionService } from '../../core/services/session.service';
import { WorkspaceStateService } from '../../core/services/workspace-state.service';
import { FormFieldComponent } from '../../shared/components/form-field/form-field.component';
import { StatusBadgeComponent } from '../../shared/components/status-badge/status-badge.component';
import { AnchorsService } from '../anchors/anchors.service';
import { DecisionPackageService } from '../decision-package/decision-package.service';
import { NotificationService } from '../../core/services/notification.service';
import { OverviewService } from './overview.service';

@Component({
  selector: 'ei-overview-page',
  standalone: true,
  imports: [ReactiveFormsModule, JsonPipe, FormFieldComponent, StatusBadgeComponent],
  templateUrl: './overview.page.html',
  styleUrl: './overview.page.css',
})
export class OverviewPageComponent {
  readonly overview = inject(OverviewService);
  private readonly workspace = inject(WorkspaceStateService);
  private readonly session = inject(SessionService);
  private readonly notifications = inject(NotificationService);
  private readonly decisionPackage = inject(DecisionPackageService);
  private readonly anchors = inject(AnchorsService);
  private readonly router = inject(Router);
  private readonly fb = inject(FormBuilder);

  readonly scopeForm = this.fb.nonNullable.group({
    business_unit_key: 'demo-platform',
    project_key: 'stage3-project',
    environment_key: 'production',
    repository_key: 'demo-infra',
    root_path: 'stage3_ecs_alb_rds',
  });

  readonly analysisForm = this.fb.nonNullable.group({
    project_id: 'stage3-project',
    snapshot_root: '/fixtures/stage3_ecs_alb_rds',
    analysis_mode: this.fb.nonNullable.control<'SOURCE_STATIC' | 'TERRAFORM_PLAN' | 'AWS_OBSERVED'>('SOURCE_STATIC'),
  });

  saveScope(): void {
    void this.overview.saveScope(this.scopeForm.getRawValue());
  }

  async createAnalysis(): Promise<void> {
    const id = await this.overview.createAnalysis(this.analysisForm.getRawValue());
    if (!id) return;
    const cfg = this.session.config();
    await this.decisionPackage.load(id);
    await this.anchors.load({
      workspaceFingerprint: cfg.workspaceFingerprint,
      analysisId: id,
      filePath: '',
      preferredOnly: cfg.preferredOnly,
    });
    this.notifications.success('Assessment completed. Inspect anchors and decision package.');
  }

  async openAnalysis(id: string): Promise<void> {
    this.workspace.selectAnalysis(id);
    const cfg = this.session.config();
    await this.decisionPackage.load(id);
    await this.anchors.load({
      workspaceFingerprint: cfg.workspaceFingerprint,
      analysisId: id,
      filePath: '',
      preferredOnly: cfg.preferredOnly,
    });
    await this.router.navigate(['/anchors']);
  }
}
