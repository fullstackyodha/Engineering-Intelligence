import { Injectable, inject, signal } from '@angular/core';
import { PipelineForm, PipelineResult } from '../../core/models/pipeline.model';
import { ApiService } from '../../core/services/api.service';
import { NotificationService } from '../../core/services/notification.service';

@Injectable({ providedIn: 'root' })
export class PipelinesService {
  private readonly api = inject(ApiService);
  private readonly notifications = inject(NotificationService);

  readonly result = signal<PipelineResult | null>(null);

  async generate(body: PipelineForm): Promise<void> {
    try {
      this.result.set(await this.api.post<PipelineResult>('/v1/pipelines/generate', body));
      this.notifications.success('Plan-only pipeline generated.');
    } catch {
      // apiErrorInterceptor surfaces the error.
    }
  }
}
