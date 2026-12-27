import { TestBed } from '@angular/core/testing';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { NotificationService } from '../../core/services/notification.service';
import { SessionService } from '../../core/services/session.service';
import { WorkspaceStateService } from '../../core/services/workspace-state.service';
import { SessionBarComponent } from './session-bar.component';

describe('SessionBarComponent', () => {
  const refresh = vi.fn().mockResolvedValue(undefined);

  beforeEach(async () => {
    localStorage.clear();
    refresh.mockClear();
    await TestBed.configureTestingModule({
      imports: [SessionBarComponent],
      providers: [{ provide: WorkspaceStateService, useValue: { refresh } }],
    }).compileComponents();
  });

  it('applies session settings to the SessionService', () => {
    const fixture = TestBed.createComponent(SessionBarComponent);
    fixture.detectChanges();
    const component = fixture.componentInstance;

    component.form.patchValue({ organizationId: 'acme', actor: 'bob', role: 'ORG_ADMIN' });
    component.applySession();

    const session = TestBed.inject(SessionService);
    expect(session.config().organizationId).toBe('acme');
    expect(session.config().role).toBe('ORG_ADMIN');
    expect(TestBed.inject(NotificationService).notice()).toContain('Session settings saved');
    expect(refresh).toHaveBeenCalledOnce();
  });
});
