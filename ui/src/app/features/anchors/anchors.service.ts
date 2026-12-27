import { Injectable, inject, signal } from '@angular/core';
import { AnchorsResponse, RecommendationAnchor } from '../../core/models/anchor.model';
import { ApiService } from '../../core/services/api.service';
import { NotificationService } from '../../core/services/notification.service';

export interface AnchorsQuery {
  workspaceFingerprint: string;
  analysisId: string;
  filePath: string;
  preferredOnly: boolean;
}

@Injectable({ providedIn: 'root' })
export class AnchorsService {
  private readonly api = inject(ApiService);
  private readonly notifications = inject(NotificationService);

  readonly anchors = signal<RecommendationAnchor[]>([]);

  deepLink(anchor: RecommendationAnchor): string {
    return this.api.anchorDeepLink(anchor);
  }

  async load(query: AnchorsQuery): Promise<void> {
    const params = new URLSearchParams();
    if (query.workspaceFingerprint.trim()) {
      params.set('workspace_fingerprint', query.workspaceFingerprint.trim());
    }
    if (query.analysisId.trim()) {
      params.set('analysis_id', query.analysisId.trim());
    }
    if (query.filePath.trim()) {
      params.set('file_path', query.filePath.trim());
    }
    params.set('preferred_only', String(query.preferredOnly));
    try {
      const res = await this.api.get<AnchorsResponse>(`/v1/anchors?${params.toString()}`);
      this.anchors.set(res.anchors || []);
      this.notifications.success(`Loaded ${this.anchors().length} anchor(s).`);
    } catch {
      // apiErrorInterceptor surfaces the error.
    }
  }
}
