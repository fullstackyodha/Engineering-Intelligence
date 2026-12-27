import { Injectable, computed, signal } from '@angular/core';
import { DEFAULT_SESSION_CONFIG, SessionConfig } from '../models/session.model';

export const SESSION_STORAGE_KEY = 'ei-console-config';

@Injectable({ providedIn: 'root' })
export class SessionService {
  readonly config = signal<SessionConfig>(this.load());

  readonly headers = computed(() => {
    const c = this.config();
    const h: Record<string, string> = {
      'X-Organization-Id': c.organizationId,
      'X-Actor': c.actor,
      'X-Role': c.role,
    };
    if (c.token.trim()) {
      h['Authorization'] = `Bearer ${c.token.trim()}`;
    }
    return h;
  });

  update(patch: Partial<SessionConfig>): void {
    const next = { ...this.config(), ...patch };
    this.config.set(next);
    try {
      localStorage.setItem(SESSION_STORAGE_KEY, JSON.stringify(next));
    } catch {
      // Session remains in memory when browser storage is unavailable.
    }
  }

  private load(): SessionConfig {
    try {
      const raw = localStorage.getItem(SESSION_STORAGE_KEY);
      return raw ? { ...DEFAULT_SESSION_CONFIG, ...JSON.parse(raw) } : { ...DEFAULT_SESSION_CONFIG };
    } catch {
      return { ...DEFAULT_SESSION_CONFIG };
    }
  }
}
