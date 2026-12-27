export interface PipelineForm {
  analysis_id: string;
  repository: string;
}

export interface PipelineResult {
  apply_allowed: boolean;
  workflow_yaml: string;
}
