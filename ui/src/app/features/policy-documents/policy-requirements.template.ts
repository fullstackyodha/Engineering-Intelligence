import { PolicyDocumentView } from '../../core/models/policy-document.model';

/** Editable starting point for human-reviewed PolicyRequirement JSON, bound to the source document. */
export function defaultRequirementsTemplate(
  doc: Pick<PolicyDocumentView, 'id' | 'policy_version_id'>,
): Record<string, unknown>[] {
  return [
    {
      requirement_id: 'ORG-NET-01',
      policy_version_id: doc.policy_version_id,
      title: 'Human-reviewed requirement title',
      description: 'Describe the rule derived from the policy document clause.',
      category: 'network_security',
      subject_selector: { resource_type: 'aws_security_group_rule' },
      condition: {
        attribute: 'cidr_blocks',
        operator: 'NOT_IN',
        expected_value: ['0.0.0.0/0', '::/0'],
      },
      evaluation_method: 'DETERMINISTIC',
      severity: 'CRITICAL',
      enforcement: 'BLOCK',
      evidence_requirements: ['terraform_attribute'],
      source_provenance: { document_id: doc.id, section: 'Review the parsed section' },
      evaluator: { id: 'graph-no-unrestricted-ingress', version: '1.0.0' },
      remediation_guidance: 'Replace broad CIDR with an approved source security group.',
    },
  ];
}
