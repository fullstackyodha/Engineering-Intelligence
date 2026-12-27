import { Injectable, inject, signal } from '@angular/core';
import { CopilotForm } from '../../core/models/copilot.model';
import { ApiService } from '../../core/services/api.service';
import { NotificationService } from '../../core/services/notification.service';

@Injectable({ providedIn: 'root' })
export class CopilotService {
  private readonly api = inject(ApiService);
  private readonly notifications = inject(NotificationService);

  readonly answer = signal<unknown>(null);

  async ask(body: CopilotForm): Promise<void> {
    try {
      this.answer.set(await this.api.post('/v1/copilot/ask', body));
      this.notifications.success('Advisory answer received.');
    } catch {
      // apiErrorInterceptor surfaces the error.
    }
  }
}
