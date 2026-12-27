import { Injectable, computed, inject, signal } from '@angular/core';
import { AnalysisListResponse, AnalysisSummary } from '../models/analysis.model';
import { ApiService } from './api.service';
import { NotificationService } from './notification.service';
import { SessionService } from './session.service';

/** Shared cross-tab workspace selection: active analysis, fingerprint and fetched analyses. */
@Injectable({ providedIn: 'root' })
export class WorkspaceStateService {
  private readonly api = inject(ApiService);
  private readonly session = inject(SessionService);
  private readonly notifications = inject(NotificationService);

  readonly context = signal<Record<string, unknown> | null>(null);
  readonly analyses = signal<AnalysisSummary[]>([]);
  readonly selectedAnalysisId = signal('');
  readonly preferredOptionId = signal('');

  readonly effectiveAnalysisId = computed(
    () => this.selectedAnalysisId() || this.analyses()[0]?.analysis_id || '',
  );

  async refresh(): Promise<void> {
    try {
      this.context.set(await this.api.get<Record<string, unknown>>('/v1/context'));
      const items = await this.api.get<AnalysisListResponse>('/v1/analyses');
      const analyses = items.items || [];
      this.analyses.set(analyses);
      const first = analyses[0];
      if (first) {
        this.adoptAnalysis(first);
      }
      this.notifications.clearError();
    } catch {
      // apiErrorInterceptor surfaces the error in the notice banner.
    }
  }

  selectAnalysis(id: string): void {
    this.selectedAnalysisId.set(id);
  }

  /** Stores the preferred option discovered in a decision package for the approvals form. */
  rememberPreferredOption(optionId: string): void {
    if (optionId && !this.preferredOptionId()) {
      this.preferredOptionId.set(optionId);
    }
  }

  /** Applies shared defaults (analysis id and workspace fingerprint) from an analysis. */
  adoptAnalysis(analysis: AnalysisSummary): void {
    if (!this.selectedAnalysisId()) {
      this.selectedAnalysisId.set(analysis.analysis_id);
    }
    if (!this.session.config().workspaceFingerprint && analysis.workspace_fingerprint) {
      this.session.update({ workspaceFingerprint: analysis.workspace_fingerprint });
    }
  }
}
