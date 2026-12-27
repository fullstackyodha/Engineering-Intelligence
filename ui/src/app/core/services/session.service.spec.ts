import { TestBed } from '@angular/core/testing';
import { beforeEach, describe, expect, it } from 'vitest';
import { DEFAULT_SESSION_CONFIG } from '../models/session.model';
import { SESSION_STORAGE_KEY, SessionService } from './session.service';

describe('SessionService', () => {
  beforeEach(() => {
    localStorage.clear();
    TestBed.configureTestingModule({});
  });

  it('loads defaults when no session is stored', () => {
    const service = TestBed.inject(SessionService);
    expect(service.config()).toEqual(DEFAULT_SESSION_CONFIG);
    expect(service.headers()['X-Organization-Id']).toBe('demo-org');
  });

  it('persists updates and includes a Bearer token when configured', () => {
    const service = TestBed.inject(SessionService);
    service.update({ organizationId: 'acme', actor: 'bob', role: 'ORG_ADMIN', token: '  jwt-value  ' });

    expect(service.config().organizationId).toBe('acme');
    expect(service.headers()).toEqual({
      'X-Organization-Id': 'acme',
      'X-Actor': 'bob',
      'X-Role': 'ORG_ADMIN',
      Authorization: 'Bearer jwt-value',
    });
    expect(JSON.parse(localStorage.getItem(SESSION_STORAGE_KEY) || '{}').actor).toBe('bob');
  });
});
