export interface AuditEntry {
  id: string;
  occurred_at: string;
  action: string;
  actor: string;
  resource_type: string;
  resource_id: string;
  reason?: string | null;
}

export interface AuditListResponse {
  items: AuditEntry[];
}
