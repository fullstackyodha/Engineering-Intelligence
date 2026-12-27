import { TestBed } from '@angular/core/testing';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { PolicyDocumentView } from '../../core/models/policy-document.model';
import { ApiService } from '../../core/services/api.service';
import { NotificationService } from '../../core/services/notification.service';
import { PolicyDocumentsService } from './policy-documents.service';

const DOC: PolicyDocumentView = {
  id: 'doc-1',
  policy_id: 'policy-1',
  policy_version_id: 'version-1',
  version: 'v2.0',
  version_status: 'DRAFT',
  filename: 'baseline.pdf',
  content_type: 'application/pdf',
  content_hash: 'abc123',
  file_size_bytes: 100,
  page_count: 1,
  section_count: 1,
  s3_bucket: 'ei-policy-docs',
  s3_key: 'orgs/demo-org/policies/ORG-BASELINE/version-1_baseline.pdf',
  s3_url: 's3://ei-policy-docs/orgs/demo-org/policies/ORG-BASELINE/version-1_baseline.pdf',
  scope_type: 'ORG',
  scope_id: 'demo-org',
  uploaded_by: 'alice',
  status: 'AVAILABLE',
};

describe('PolicyDocumentsService', () => {
  let service: PolicyDocumentsService;
  let api: { get: ReturnType<typeof vi.fn>; put: ReturnType<typeof vi.fn>; postForm: ReturnType<typeof vi.fn> };
  let notifications: NotificationService;

  beforeEach(() => {
    api = {
      get: vi.fn(),
      put: vi.fn(),
      postForm: vi.fn(),
    };
    TestBed.configureTestingModule({
      providers: [{ provide: ApiService, useValue: api }],
    });
    service = TestBed.inject(PolicyDocumentsService);
    notifications = TestBed.inject(NotificationService);
  });

  it('rejects markdown files and oversized documents', () => {
    service.setFile(new File(['# md'], 'policy.md', { type: 'text/markdown' }));
    expect(service.selectedFile()).toBeNull();
    expect(notifications.lastError()).toContain('Only .pdf and .docx');

    const big = new File([new Uint8Array(10 * 1024 * 1024 + 1)], 'large.pdf', {
      type: 'application/pdf',
    });
    service.setFile(big);
    expect(service.selectedFile()).toBeNull();
    expect(notifications.lastError()).toContain('10 MB');

    const valid = new File(['%PDF-1.4'], 'baseline.pdf', { type: 'application/pdf' });
    service.setFile(valid);
    expect(service.selectedFile()).toBe(valid);
  });

  it('uses the server requirements when present and a bound template otherwise', async () => {
    api.get.mockResolvedValueOnce({ requirements: [{ requirement_id: 'ORG-NET-01' }] });
    await service.loadRequirements(DOC);
    expect(JSON.parse(service.requirementsJson())).toEqual([{ requirement_id: 'ORG-NET-01' }]);

    api.get.mockResolvedValueOnce({ requirements: [] });
    await service.loadRequirements(DOC);
    expect(JSON.parse(service.requirementsJson())[0].source_provenance.document_id).toBe('doc-1');
  });

  it('refuses to publish malformed JSON', async () => {
    service.setRequirementsJson('{not json');
    await service.publishRequirements(DOC);
    expect(api.put).not.toHaveBeenCalled();
    expect(notifications.lastError()).toContain('Invalid requirements JSON');
  });

  it('builds multipart upload data with an organization scope fallback', async () => {
    service.setFile(new File(['%PDF-1.4'], 'baseline.pdf', { type: 'application/pdf' }));
    api.postForm.mockResolvedValueOnce({ document: DOC, ingestion: { sections: 1 }, ai_draft_advisory: true });
    api.get.mockImplementation((path: string) => {
      if (path === '/v1/policy-documents') return Promise.resolve({ items: [DOC] });
      if (path === `/v1/policy-documents/${DOC.id}`) return Promise.resolve(DOC);
      if (path === `/v1/policies/${DOC.policy_version_id}/requirements`) {
        return Promise.resolve({ requirements: [] });
      }
      return Promise.reject(new Error(`Unexpected path: ${path}`));
    });

    await service.upload(
      {
        policy_key: 'ORG-BASELINE',
        version: 'v2.0',
        scope_type: 'ORG',
        scope_key: '',
        change_summary: 'Annual review',
      },
      'demo-org',
    );

    const [, form] = api.postForm.mock.calls[0];
    expect(form).toBeInstanceOf(FormData);
    expect(form.get('scope_key')).toBe('demo-org');
    expect(form.get('change_summary')).toBe('Annual review');
    expect(service.selected()).toEqual(DOC);
    expect(notifications.notice()).toContain('DRAFT version');
  });
});
