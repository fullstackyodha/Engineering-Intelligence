export type AnalysisMode = 'SOURCE_STATIC' | 'TERRAFORM_PLAN' | 'AWS_OBSERVED';

export interface AnalysisSummary {
  analysis_id: string;
  project_id: string;
  environment_id?: string | null;
  status: string;
  analysis_mode: string;
  workspace_fingerprint?: string | null;
  coverage?: Record<string, unknown> | null;
  limitations?: string[] | null;
  created_at: string;
}

export interface AnalysisListResponse {
  items: AnalysisSummary[];
}

export interface ScopeMappingForm {
  business_unit_key: string;
  project_key: string;
  environment_key: string;
  repository_key: string;
  root_path: string;
}

export interface CreateAnalysisForm {
  project_id: string;
  snapshot_root: string;
  analysis_mode: AnalysisMode;
}
