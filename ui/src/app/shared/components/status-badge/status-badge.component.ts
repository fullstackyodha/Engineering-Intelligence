import { Component, computed, input } from '@angular/core';

export type BadgeVariant = 'pass' | 'fail' | 'unknown' | 'neutral';

const PASS = new Set(['PASS', 'COMPLETED', 'APPROVED', 'TERRAFORM_VALIDATED', 'SUPPORTED']);
const FAIL = new Set(['FAIL', 'FAILED']);
const UNKNOWN = new Set(['DRAFT', 'STATIC_ASSESSED', 'UNKNOWN', 'UNVERIFIED', 'PARTIAL']);

@Component({
  selector: 'ei-status-badge',
  standalone: true,
  templateUrl: './status-badge.component.html',
  styleUrl: './status-badge.component.css',
})
export class StatusBadgeComponent {
  readonly status = input.required<string>();
  readonly label = input<string>('');
  readonly variant = input<BadgeVariant | null>(null);

  readonly resolvedVariant = computed<BadgeVariant>(() => {
    const explicit = this.variant();
    if (explicit) return explicit;
    const s = this.status().toUpperCase();
    if (PASS.has(s)) return 'pass';
    if (FAIL.has(s)) return 'fail';
    if (UNKNOWN.has(s)) return 'unknown';
    return 'neutral';
  });

  readonly text = computed(() => this.label() || this.status());
}
