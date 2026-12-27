import { Injectable, inject, signal } from '@angular/core';
import { PackageView } from '../../core/models/decision-package.model';
import { ApiService } from '../../core/services/api.service';
import { NotificationService } from '../../core/services/notification.service';
import { WorkspaceStateService } from '../../core/services/workspace-state.service';

@Injectable({ providedIn: 'root' })
export class DecisionPackageService {
  private readonly api = inject(ApiService);
  private readonly notifications = inject(NotificationService);
  private readonly workspace = inject(WorkspaceStateService);

  readonly pkg = signal<PackageView | null>(null);

  async load(analysisId: string): Promise<void> {
    if (!analysisId || analysisId === '—') return;
    try {
      const pkg = await this.api.get<PackageView>(`/v1/analyses/${analysisId}/decision-package`);
      this.pkg.set(pkg);
      const preferred = pkg.recommendation?.preferred_option_id;
      if (preferred) {
        this.workspace.rememberPreferredOption(preferred);
      }
      this.notifications.success('Decision package loaded.');
    } catch {
      // apiErrorInterceptor surfaces the error.
    }
  }
}
