export type PolicyScopeType = 'ORG' | 'BUSINESS_UNIT' | 'PROJECT' | 'ENVIRONMENT';

export interface ParsedSection {
  heading: string;
  text: string;
  location: string;
}

export interface PolicyDocumentView {
  id: string;
  policy_id: string;
  policy_version_id: string;
  version?: string | null;
  version_status?: string | null;
  filename: string;
  content_type: string;
  content_hash: string;
  file_size_bytes: number;
  page_count: number;
  section_count: number;
  s3_bucket: string;
  s3_key: string;
  s3_url: string;
  scope_type: string;
  scope_id: string | null;
  uploaded_by: string;
  status: string;
  created_at?: string | null;
  parsed_text?: string;
  parsed_sections?: ParsedSection[];
  ai_draft?: string | null;
  ai_draft_model_version?: string | null;
  ai_draft_prompt_version?: string | null;
  ai_draft_advisory?: boolean;
}

export interface PolicyDocumentListResponse {
  items: PolicyDocumentView[];
}

export interface PolicyUploadForm {
  policy_key: string;
  version: string;
  scope_type: PolicyScopeType;
  scope_key: string;
  change_summary: string;
}

export interface PolicyDocumentFilter {
  scope_type: '' | PolicyScopeType;
  policy_key: string;
}

export interface PolicyUploadResponse {
  document: PolicyDocumentView;
  ingestion: {
    sections: number;
    [key: string]: unknown;
  };
  ai_draft_advisory: boolean;
}

export interface PolicyDocumentDownloadLink {
  url: string;
  filename: string;
}

export interface RequirementsResponse {
  requirements: Record<string, unknown>[];
}
