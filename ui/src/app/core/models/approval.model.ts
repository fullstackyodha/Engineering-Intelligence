export interface ApprovalForm {
  analysis_id: string;
  option_id: string;
  plan_fingerprint: string;
  reason: string;
}

export interface ExecutionForm {
  approval_id: string;
  mode: 'PR' | 'APPLY';
}

export interface ApprovalResponse {
  id: string;
}
