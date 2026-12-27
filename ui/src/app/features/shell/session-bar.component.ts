import { Component, OnInit, inject } from '@angular/core';
import { FormBuilder, ReactiveFormsModule } from '@angular/forms';
import { ROLES, SessionConfig } from '../../core/models/session.model';
import { NotificationService } from '../../core/services/notification.service';
import { SessionService } from '../../core/services/session.service';
import { WorkspaceStateService } from '../../core/services/workspace-state.service';
import { FormFieldComponent } from '../../shared/components/form-field/form-field.component';

@Component({
  selector: 'ei-session-bar',
  standalone: true,
  imports: [ReactiveFormsModule, FormFieldComponent],
  templateUrl: './session-bar.component.html',
  styleUrl: './session-bar.component.css',
})
export class SessionBarComponent implements OnInit {
  private readonly fb = inject(FormBuilder);
  private readonly session = inject(SessionService);
  private readonly notifications = inject(NotificationService);
  private readonly workspace = inject(WorkspaceStateService);

  readonly roles = ROLES;
  readonly form = this.fb.nonNullable.group({
    endpoint: '',
    organizationId: '',
    actor: '',
    role: this.fb.nonNullable.control<SessionConfig['role']>('ANALYST'),
    token: '',
  });

  ngOnInit(): void {
    const c = this.session.config();
    this.form.patchValue({
      endpoint: c.endpoint,
      organizationId: c.organizationId,
      actor: c.actor,
      role: c.role,
      token: c.token,
    });
  }

  applySession(): void {
    this.session.update(this.form.getRawValue());
    this.notifications.success('Session settings saved to this browser.');
    void this.workspace.refresh();
  }
}
