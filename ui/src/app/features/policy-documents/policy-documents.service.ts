import { DestroyRef, Injectable, inject, signal } from '@angular/core';
import {
  PolicyDocumentDownloadLink,
  PolicyDocumentFilter,
  PolicyDocumentListResponse,
  PolicyDocumentView,
  PolicyUploadForm,
  PolicyUploadResponse,
  RequirementsResponse,
} from '../../core/models/policy-document.model';
import { ApiService } from '../../core/services/api.service';
import { NotificationService } from '../../core/services/notification.service';
import { defaultRequirementsTemplate } from './policy-requirements.template';

export const MAX_POLICY_DOC_BYTES = 10 * 1024 * 1024;
const ALLOWED_EXTENSIONS = ['.pdf', '.docx'];

@Injectable({ providedIn: 'root' })
export class PolicyDocumentsService {
  private readonly api = inject(ApiService);
  private readonly notifications = inject(NotificationService);
  private readonly destroyRef = inject(DestroyRef);

  readonly documents = signal<PolicyDocumentView[]>([]);
  readonly selected = signal<PolicyDocumentView | null>(null);
  readonly uploadResult = signal<PolicyUploadResponse | null>(null);
  readonly selectedFile = signal<File | null>(null);
  readonly requirementsJson = signal('');
  readonly filter = signal<PolicyDocumentFilter>({ scope_type: '', policy_key: '' });

  private readonly objectUrls: string[] = [];
  private readonly revokeTimers: ReturnType<typeof setTimeout>[] = [];

  constructor() {
    this.destroyRef.onDestroy(() => {
      this.revokeTimers.forEach(clearTimeout);
      this.objectUrls.forEach((url) => URL.revokeObjectURL(url));
    });
  }

  setFile(file: File | null): void {
    if (!file) {
      this.selectedFile.set(null);
      return;
    }
    const name = file.name.toLowerCase();
    if (!ALLOWED_EXTENSIONS.some((ext) => name.endsWith(ext))) {
      this.notifications.error('Only .pdf and .docx policy documents are supported.');
      this.selectedFile.set(null);
      return;
    }
    if (file.size > MAX_POLICY_DOC_BYTES) {
      this.notifications.error('Policy document exceeds the 10 MB upload limit.');
      this.selectedFile.set(null);
      return;
    }
    this.notifications.clearError();
    this.selectedFile.set(file);
  }

  async upload(form: PolicyUploadForm, organizationId: string): Promise<void> {
    const file = this.selectedFile();
    if (!file) return;
    const body = new FormData();
    body.set('file', file);
    body.set('policy_key', form.policy_key);
    body.set('version', form.version);
    body.set('scope_type', form.scope_type);
    body.set('scope_key', form.scope_key || organizationId);
    if (form.change_summary) body.set('change_summary', form.change_summary);
    try {
      const res = await this.api.postForm<PolicyUploadResponse>('/v1/policy-documents', body);
      this.uploadResult.set(res);
      this.selectedFile.set(null);
      await this.loadDocuments();
      await this.viewDocument(res.document);
      this.notifications.success('Policy document uploaded to private storage and parsed into a DRAFT version.');
    } catch {
      // apiErrorInterceptor surfaces the error.
    }
  }

  setFilter(filter: PolicyDocumentFilter): void {
    this.filter.set(filter);
  }

  async loadDocuments(): Promise<void> {
    const filter = this.filter();
    const params = new URLSearchParams();
    if (filter.scope_type) params.set('scope_type', filter.scope_type);
    if (filter.policy_key.trim()) params.set('policy_key', filter.policy_key.trim());
    const suffix = params.toString() ? `?${params.toString()}` : '';
    try {
      const res = await this.api.get<PolicyDocumentListResponse>(`/v1/policy-documents${suffix}`);
      this.documents.set(res.items || []);
      this.notifications.success(`Loaded ${this.documents().length} policy document(s).`);
    } catch {
      // apiErrorInterceptor surfaces the error.
    }
  }

  async viewDocument(doc: PolicyDocumentView): Promise<void> {
    try {
      const full = await this.api.get<PolicyDocumentView>(`/v1/policy-documents/${doc.id}`);
      this.selected.set(full);
      await this.loadRequirements(full);
      this.notifications.success(`Parsed content loaded for ${doc.filename}.`);
    } catch {
      // apiErrorInterceptor surfaces the error.
    }
  }

  async openDocument(doc: PolicyDocumentView, inline: boolean): Promise<void> {
    try {
      const link = await this.api.get<PolicyDocumentDownloadLink>(
        `/v1/policy-documents/${doc.id}/download?inline=${inline}`,
      );
      const blob = await this.api.fetchBlob(link.url);
      const objectUrl = URL.createObjectURL(blob);
      this.objectUrls.push(objectUrl);
      const timer = setTimeout(() => this.revokeUrl(objectUrl), 60_000);
      this.revokeTimers.push(timer);
      if (inline) {
        window.open(objectUrl, '_blank');
      } else {
        const a = document.createElement('a');
        a.href = objectUrl;
        a.download = link.filename;
        a.click();
      }
      this.notifications.success('Short-lived document link opened.');
    } catch {
      // apiErrorInterceptor surfaces the error.
    }
  }

  async loadRequirements(doc: PolicyDocumentView): Promise<void> {
    try {
      const res = await this.api.get<RequirementsResponse>(
        `/v1/policies/${doc.policy_version_id}/requirements`,
      );
      this.requirementsJson.set(
        res.requirements?.length
          ? JSON.stringify(res.requirements, null, 2)
          : JSON.stringify(defaultRequirementsTemplate(doc), null, 2),
      );
    } catch {
      // apiErrorInterceptor surfaces the error.
    }
  }

  setRequirementsJson(value: string): void {
    this.requirementsJson.set(value);
  }

  async publishRequirements(doc: PolicyDocumentView): Promise<void> {
    let requirements: unknown[];
    try {
      requirements = JSON.parse(this.requirementsJson());
      if (!Array.isArray(requirements) || !requirements.length) {
        throw new Error('Expected a non-empty JSON array');
      }
    } catch (err) {
      this.notifications.error(`Invalid requirements JSON: ${String(err)}`);
      return;
    }
    try {
      await this.api.put(`/v1/policies/${doc.policy_version_id}/requirements`, { requirements });
      await this.loadDocuments();
      await this.viewDocument(doc);
      this.notifications.success('Validated requirements published to DRAFT version. Human approval still required.');
    } catch {
      // apiErrorInterceptor surfaces the error.
    }
  }

  async approveVersion(doc: PolicyDocumentView): Promise<void> {
    try {
      await this.api.post(`/v1/policies/${doc.policy_version_id}/approve`, {
        reason: 'Human policy review completed in console',
      });
      await this.loadDocuments();
      await this.viewDocument(doc);
      this.notifications.success('Policy version approved and frozen. Assign it at the desired scope to make it effective.');
    } catch {
      // apiErrorInterceptor surfaces the error.
    }
  }

  private revokeUrl(url: string): void {
    URL.revokeObjectURL(url);
    const index = this.objectUrls.indexOf(url);
    if (index >= 0) this.objectUrls.splice(index, 1);
  }
}
