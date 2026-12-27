import { Injectable, inject, signal } from '@angular/core';
import { ApprovalForm, ApprovalResponse, ExecutionForm } from '../../core/models/approval.model';
import { ApiService } from '../../core/services/api.service';
import { NotificationService } from '../../core/services/notification.service';
import { AuditService } from '../audit/audit.service';

@Injectable({ providedIn: 'root' })
export class ApprovalsService {
  private readonly api = inject(ApiService);
  private readonly notifications = inject(NotificationService);
  private readonly audit = inject(AuditService);

  readonly executionResult = signal<unknown>(null);

  async approve(body: ApprovalForm): Promise<ApprovalResponse | null> {
    try {
      const res = await this.api.post<ApprovalResponse>(
        `/v1/analyses/${body.analysis_id}/approvals`,
        {
          option_id: body.option_id,
          plan_fingerprint: body.plan_fingerprint || null,
          reason: body.reason,
        },
      );
      await this.audit.load(false);
      this.notifications.success('Approval recorded. Execute as PR or explicitly authorized APPLY.');
      return res;
    } catch {
      // apiErrorInterceptor surfaces the error.
      return null;
    }
  }

  async execute(body: ExecutionForm): Promise<void> {
    try {
      this.executionResult.set(
        await this.api.post(`/v1/approvals/${body.approval_id}/execute`, {
          mode: body.mode,
        }),
      );
      await this.audit.load(false);
      this.notifications.success('Authorized execution finished.');
    } catch {
      // apiErrorInterceptor surfaces the error.
    }
  }
}
