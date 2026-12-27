import { provideHttpClient, withInterceptors } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { beforeEach, describe, expect, it } from 'vitest';
import { apiErrorInterceptor } from '../interceptors/api-error.interceptor';
import { sessionHeadersInterceptor } from '../interceptors/session-headers.interceptor';
import { ApiService } from './api.service';
import { NotificationService } from './notification.service';
import { SessionService } from './session.service';

describe('ApiService and interceptors', () => {
  let api: ApiService;
  let http: HttpTestingController;
  let notifications: NotificationService;

  beforeEach(() => {
    localStorage.clear();
    TestBed.configureTestingModule({
      providers: [
        provideHttpClient(withInterceptors([sessionHeadersInterceptor, apiErrorInterceptor])),
        provideHttpClientTesting(),
      ],
    });
    api = TestBed.inject(ApiService);
    http = TestBed.inject(HttpTestingController);
    notifications = TestBed.inject(NotificationService);
    TestBed.inject(SessionService).update({ organizationId: 'acme', actor: 'bob', role: 'VIEWER' });
  });

  it('attaches tenant and actor headers to API requests', async () => {
    const pending = api.get<{ items: unknown[] }>('/v1/analyses');
    const req = http.expectOne('/v1/analyses');
    expect(req.request.headers.get('X-Organization-Id')).toBe('acme');
    expect(req.request.headers.get('X-Actor')).toBe('bob');
    expect(req.request.headers.get('X-Role')).toBe('VIEWER');
    req.flush({ items: [] });
    await expect(pending).resolves.toEqual({ items: [] });
    http.verify();
  });

  it('normalizes API errors into the notification banner', async () => {
    const pending = api.get('/v1/policy-documents');
    http.expectOne('/v1/policy-documents').flush({ detail: 'Capability denied: upload' }, { status: 403, statusText: 'Forbidden' });
    await expect(pending).rejects.toThrow('403: Capability denied: upload');
    expect(notifications.lastError()).toBe('403: Capability denied: upload');
    http.verify();
  });

  it('does not leak auth headers to external presigned S3 URLs', async () => {
    const pending = api.fetchBlob('https://policy-docs.s3.amazonaws.com/signed');
    const req = http.expectOne('https://policy-docs.s3.amazonaws.com/signed');
    expect(req.request.headers.has('X-Organization-Id')).toBe(false);
    expect(req.request.headers.has('Authorization')).toBe(false);
    req.flush(new Blob(['pdf']));
    await expect(pending).resolves.toBeInstanceOf(Blob);
    http.verify();
  });
});
