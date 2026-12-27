import { Component, OnInit, inject } from '@angular/core';
import { StatusBadgeComponent } from '../../shared/components/status-badge/status-badge.component';
import { FindingsService } from './findings.service';

@Component({
  selector: 'ei-findings-page',
  standalone: true,
  imports: [StatusBadgeComponent],
  templateUrl: './findings.page.html',
})
export class FindingsPageComponent implements OnInit {
  readonly findings = inject(FindingsService);

  ngOnInit(): void {
    void this.findings.load();
  }

  onTransitionInput(id: string, event: Event): void {
    this.findings.setTransition(id, (event.target as HTMLInputElement).value);
  }
}
