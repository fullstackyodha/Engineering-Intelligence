import { Injectable, signal } from '@angular/core';

@Injectable({ providedIn: 'root' })
export class NotificationService {
  readonly notice = signal('');
  readonly lastError = signal('');

  success(message: string): void {
    this.lastError.set('');
    this.notice.set(message);
  }

  error(message: string): void {
    this.notice.set('');
    this.lastError.set(message);
  }

  clear(): void {
    this.notice.set('');
    this.lastError.set('');
  }

  clearError(): void {
    this.lastError.set('');
  }
}
