import { Injectable, inject, signal } from '@angular/core';
import { AuditEntry, AuditListResponse } from '../../core/models/audit.model';
import { ApiService } from '../../core/services/api.service';
import { NotificationService } from '../../core/services/notification.service';

@Injectable({ providedIn: 'root' })
export class AuditService {
  private readonly api = inject(ApiService);
  private readonly notifications = inject(NotificationService);

  readonly entries = signal<AuditEntry[]>([]);

  async load(announce = true): Promise<void> {
    try {
      const res = await this.api.get<AuditListResponse>('/v1/audit-logs');
      this.entries.set(res.items || []);
      if (announce) {
        this.notifications.success('Audit log refreshed.');
      }
    } catch {
      // apiErrorInterceptor surfaces the error.
    }
  }
}
