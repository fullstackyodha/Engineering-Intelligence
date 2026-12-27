export interface OptionView {
  option_id: string;
  summary?: string;
  validation_status?: string;
  assumptions?: string[];
  ai_assumptions?: string[];
  evidence_gaps?: string[];
  reviewer_questions?: string[];
}

export interface PolicyOutcomeView {
  requirement_id?: string;
  outcome?: string;
  policy_scope?: string;
}

export interface AiClaimView {
  claim_text: string;
  verification_status: string;
  evidence_refs?: string[];
}

export interface ValidationView {
  status?: string;
  stage?: string;
  plan_actions?: Record<string, string>;
  post_change_policy_outcomes?: Record<string, string>;
  destructive?: boolean;
  notes?: string[];
}

export interface PatchView {
  option_id: string;
  source_file: string;
  unified_diff: string;
}

export interface PackageView {
  analysis_id?: string;
  policy_outcomes?: PolicyOutcomeView[];
  ai_verified_claims?: AiClaimView[];
  validation?: ValidationView;
  recommendation?: {
    preferred_option_id?: string;
    options?: OptionView[];
  };
  patches?: PatchView[];
}
