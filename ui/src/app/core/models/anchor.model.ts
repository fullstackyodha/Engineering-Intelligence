export interface RecommendationAnchor {
  schema_version: string;
  analysis_id: string;
  organization_id: string;
  business_unit_id?: string | null;
  project_id: string;
  environment_id?: string | null;
  repository_id?: string | null;
  commit_sha?: string | null;
  workspace_fingerprint?: string | null;
  file_path: string;
  line_start: number;
  line_end: number;
  tf_address: string;
  requirement_id: string;
  policy_version_id?: string | null;
  policy_scope: string;
  finding_id?: string | null;
  option_id: string;
  preferred_option_id?: string | null;
  is_preferred: boolean;
  before_text: string;
  after_text: string;
  unified_diff: string;
  summary: string;
  plan_action: string;
  destructive: boolean;
  validation_status: string;
  evidence_refs: string[];
  assumptions: string[];
  ai_assumptions: string[];
  evidence_gaps: string[];
  reviewer_questions: string[];
}

export interface AnchorsResponse {
  anchors: RecommendationAnchor[];
}

export interface AnchorFilter {
  analysis_id: string;
  file_path: string;
}
