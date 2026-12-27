import { describe, expect, it } from 'vitest';
import { defaultRequirementsTemplate } from './policy-requirements.template';

describe('defaultRequirementsTemplate', () => {
  it('binds requirements to the source document and policy version', () => {
    const result = defaultRequirementsTemplate({
      id: 'doc-123',
      policy_version_id: 'version-456',
    });
    expect(result).toHaveLength(1);
    expect(result[0]['requirement_id']).toBe('ORG-NET-01');
    expect(result[0]['policy_version_id']).toBe('version-456');
    expect(result[0]['source_provenance']).toMatchObject({ document_id: 'doc-123' });
  });
});
