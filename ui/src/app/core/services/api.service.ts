import { HttpClient, HttpContext } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';
import { firstValueFrom } from 'rxjs';
import { EXTERNAL_REQUEST } from '../http/request-context';
import { RecommendationAnchor } from '../models/anchor.model';
import { SessionService } from './session.service';

@Injectable({ providedIn: 'root' })
export class ApiService {
  private readonly http = inject(HttpClient);
  private readonly session = inject(SessionService);

  private url(path: string): string {
    return `${this.session.config().endpoint.replace(/\/$/, '')}${path}`;
  }

  private isConfiguredApiUrl(url: string): boolean {
    try {
      return new URL(url).origin === new URL(this.url('/')).origin;
    } catch {
      return false;
    }
  }

  get<T>(path: string): Promise<T> {
    return firstValueFrom(this.http.get<T>(this.url(path)));
  }

  post<T>(path: string, body: unknown = {}): Promise<T> {
    return firstValueFrom(this.http.post<T>(this.url(path), body));
  }

  put<T>(path: string, body: unknown): Promise<T> {
    return firstValueFrom(this.http.put<T>(this.url(path), body));
  }

  postForm<T>(path: string, form: FormData): Promise<T> {
    return firstValueFrom(this.http.post<T>(this.url(path), form));
  }

  /** Fetch a presigned S3 URL or authenticated local content URL as a browser blob. */
  async fetchBlob(url: string): Promise<Blob> {
    const relative = !/^https?:\/\//i.test(url);
    const external = !relative && !this.isConfiguredApiUrl(url);
    const resp = await firstValueFrom(
      this.http.get(url, {
        observe: 'response',
        responseType: 'blob',
        context: new HttpContext().set(EXTERNAL_REQUEST, external),
      }),
    );
    if (!resp.body) {
      throw new Error('Empty document response');
    }
    return resp.body as Blob;
  }

  anchorDeepLink(anchor: RecommendationAnchor): string {
    const filePath = anchor.file_path.replace(/\\/g, '/').replace(/^\/+/, '');
    return `vscode://file/${encodeURI(filePath)}:${anchor.line_start}`;
  }
}
