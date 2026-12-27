export type FindingStatus = 'OPEN' | 'ACCEPTED_RISK' | 'FALSE_POSITIVE';

export interface Finding {
  id: string;
  fingerprint: string;
  rule_family: string;
  title: string;
  status: string;
}

export interface FindingListResponse {
  items: Finding[];
}
