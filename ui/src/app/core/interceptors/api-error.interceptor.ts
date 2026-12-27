import { HttpErrorResponse, HttpInterceptorFn } from '@angular/common/http';
import { inject } from '@angular/core';
import { catchError, throwError } from 'rxjs';
import { EXTERNAL_REQUEST } from '../http/request-context';
import { NotificationService } from '../services/notification.service';

export function formatApiError(err: HttpErrorResponse, external: boolean): string {
  if (err.error instanceof Blob) {
    return `${err.status}: Could not fetch policy document`;
  }
  const detail =
    typeof err.error === 'string'
      ? err.error
      : (err.error?.detail ?? err.error?.title ?? (external ? 'Could not fetch policy document' : 'Request failed'));
  if (err.status === 0 && !external) {
    return `Cannot reach API: ${err.message}`;
  }
  return `${err.status}: ${detail}`;
}

export const apiErrorInterceptor: HttpInterceptorFn = (req, next) => {
  const notifications = inject(NotificationService);
  notifications.clearError();
  const external = req.context.get(EXTERNAL_REQUEST);
  return next(req).pipe(
    catchError((err: HttpErrorResponse) => {
      const message = formatApiError(err, external);
      notifications.error(message);
      return throwError(() => new Error(message));
    }),
  );
};
