import { Injectable, inject } from '@angular/core';
import { CreateAnalysisForm, ScopeMappingForm } from '../../core/models/analysis.model';
import { ApiService } from '../../core/services/api.service';
import { NotificationService } from '../../core/services/notification.service';
import { WorkspaceStateService } from '../../core/services/workspace-state.service';

@Injectable({ providedIn: 'root' })
export class OverviewService {
  private readonly api = inject(ApiService);
  private readonly notifications = inject(NotificationService);
  readonly workspace = inject(WorkspaceStateService);

  async saveScope(s: ScopeMappingForm): Promise<void> {
    try {
      if (s.business_unit_key) {
        await this.api.post('/v1/scope/business-units', {
          key: s.business_unit_key,
          name: s.business_unit_key,
        });
      }
      if (s.project_key) {
        await this.api.post('/v1/scope/projects', {
          key: s.project_key,
          name: s.project_key,
          business_unit_key: s.business_unit_key || null,
        });
      }
      if (s.environment_key && s.project_key) {
        await this.api.post('/v1/scope/environments', {
          key: s.environment_key,
          project_key: s.project_key,
          account_ids: ['111122223333'],
          regions: ['us-east-1'],
        });
      }
      if (s.repository_key && s.project_key) {
        await this.api.post('/v1/scope/repositories', {
          key: s.repository_key,
          project_key: s.project_key,
          root_path: s.root_path,
        });
      }
      await this.workspace.refresh();
      this.notifications.success('Scope mapping saved.');
    } catch {
      // apiErrorInterceptor surfaces the error.
    }
  }

  async createAnalysis(form: CreateAnalysisForm): Promise<string | null> {
    try {
      const res = await this.api.post<{ analysis_id: string }>('/v1/analyses', {
        ...form,
        run_async: false,
        idempotency_key: null,
      });
      this.workspace.selectAnalysis(res.analysis_id);
      await this.workspace.refresh();
      return res.analysis_id;
    } catch {
      // apiErrorInterceptor surfaces the error.
      return null;
    }
  }
}
