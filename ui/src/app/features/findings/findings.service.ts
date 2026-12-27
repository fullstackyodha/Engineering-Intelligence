import { Injectable, inject, signal } from '@angular/core';
import { Finding, FindingListResponse } from '../../core/models/finding.model';
import { ApiService } from '../../core/services/api.service';
import { NotificationService } from '../../core/services/notification.service';

@Injectable({ providedIn: 'root' })
export class FindingsService {
  private readonly api = inject(ApiService);
  private readonly notifications = inject(NotificationService);

  readonly findings = signal<Finding[]>([]);
  readonly transitions = signal<Record<string, string>>({});

  async load(): Promise<void> {
    try {
      const res = await this.api.get<FindingListResponse>('/v1/findings');
      this.findings.set(res.items || []);
      this.notifications.success('Findings refreshed.');
    } catch {
      // apiErrorInterceptor surfaces the error.
    }
  }

  setTransition(id: string, status: string): void {
    this.transitions.update((current) => ({ ...current, [id]: status }));
  }

  async transition(id: string): Promise<void> {
    const toStatus = this.transitions()[id] || 'OPEN';
    try {
      await this.api.post(`/v1/findings/${id}/transition`, {
        to_status: toStatus,
        reason: 'Console triage',
      });
      await this.load();
      this.notifications.success('Finding status updated.');
    } catch {
      // apiErrorInterceptor surfaces the error.
    }
  }
}
