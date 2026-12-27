import { HttpInterceptorFn } from '@angular/common/http';
import { inject } from '@angular/core';
import { EXTERNAL_REQUEST } from '../http/request-context';
import { SessionService } from '../services/session.service';

export const sessionHeadersInterceptor: HttpInterceptorFn = (req, next) => {
  if (req.context.get(EXTERNAL_REQUEST)) {
    return next(req);
  }
  const headers = inject(SessionService).headers();
  return next(req.clone({ setHeaders: headers }));
};
