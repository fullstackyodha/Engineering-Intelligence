import { Component, OnInit, inject } from '@angular/core';
import { RouterLink, RouterLinkActive, RouterOutlet } from '@angular/router';
import { NotificationService } from './core/services/notification.service';
import { SessionService } from './core/services/session.service';
import { WorkspaceStateService } from './core/services/workspace-state.service';
import { CONSOLE_TABS } from './app.routes';
import { NoticeBannerComponent } from './shared/components/notice-banner/notice-banner.component';
import { SessionBarComponent } from './features/shell/session-bar.component';

@Component({
  selector: 'ei-root',
  standalone: true,
  imports: [RouterOutlet, RouterLink, RouterLinkActive, SessionBarComponent, NoticeBannerComponent],
  templateUrl: './app.component.html',
  styleUrl: './app.component.css',
})
export class AppComponent implements OnInit {
  readonly notifications = inject(NotificationService);
  readonly session = inject(SessionService);
  private readonly workspace = inject(WorkspaceStateService);
  readonly tabs = CONSOLE_TABS;

  ngOnInit(): void {
    void this.workspace.refresh();
  }
}
