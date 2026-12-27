import { TestBed } from '@angular/core/testing';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { ApiService } from '../../core/services/api.service';
import { PolicyDocumentsPageComponent } from './policy-documents.page';

describe('PolicyDocumentsPageComponent', () => {
  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [PolicyDocumentsPageComponent],
      providers: [{ provide: ApiService, useValue: { get: vi.fn().mockResolvedValue({ items: [] }) } }],
    }).compileComponents();
  });

  it('composes upload, library and detail components and loads the library', async () => {
    const fixture = TestBed.createComponent(PolicyDocumentsPageComponent);
    fixture.detectChanges();
    await fixture.whenStable();

    const html = fixture.nativeElement as HTMLElement;
    expect(html.querySelector('ei-policy-upload-form')).not.toBeNull();
    expect(html.querySelector('ei-policy-document-library')).not.toBeNull();
    expect(html.querySelector('ei-policy-document-detail')).not.toBeNull();
    expect(fixture.componentInstance.service.documents()).toEqual([]);
  });
});
