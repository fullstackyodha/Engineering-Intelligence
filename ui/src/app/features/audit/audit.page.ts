import { Component, OnInit, inject } from '@angular/core';
import { EmptyStateComponent } from '../../shared/components/empty-state/empty-state.component';
import { AuditService } from './audit.service';

@Component({
  selector: 'ei-audit-page',
  standalone: true,
  imports: [EmptyStateComponent],
  templateUrl: './audit.page.html',
  styleUrl: './audit.page.css',
})
export class AuditPageComponent implements OnInit {
  readonly audit = inject(AuditService);

  ngOnInit(): void {
    void this.audit.load();
  }
}
