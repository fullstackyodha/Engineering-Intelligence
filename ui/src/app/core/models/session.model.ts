export type Role =
  | 'VIEWER'
  | 'ANALYST'
  | 'APPROVER'
  | 'ADMIN'
  | 'SECURITY_APPROVER'
  | 'PROJECT_LEAD'
  | 'BU_MANAGER'
  | 'ORG_ADMIN';

export const ROLES: readonly Role[] = [
  'VIEWER',
  'ANALYST',
  'APPROVER',
  'ADMIN',
  'SECURITY_APPROVER',
  'PROJECT_LEAD',
  'BU_MANAGER',
  'ORG_ADMIN',
];

export interface SessionConfig {
  endpoint: string;
  organizationId: string;
  actor: string;
  role: Role;
  token: string;
  workspaceFingerprint: string;
  preferredOnly: boolean;
}

export const DEFAULT_SESSION_CONFIG: SessionConfig = {
  endpoint: '',
  organizationId: 'demo-org',
  actor: 'alice',
  role: 'ANALYST',
  token: '',
  workspaceFingerprint: '',
  preferredOnly: true,
};
