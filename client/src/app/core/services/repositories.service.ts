import { HttpClient } from '@angular/common/http';
import { Injectable } from '@angular/core';
import { Observable } from 'rxjs';
import { environment } from '../../../environments/environment';
import { CreateRepositoryRequest, Repository, RepositoryAccessGrant } from '../models';

@Injectable({ providedIn: 'root' })
export class RepositoriesService {
  private readonly baseUrl = `${environment.apiBaseUrl}/repositories`;

  constructor(private readonly http: HttpClient) {}

  /** Repositories the current user created, or was explicitly granted
   *  access to (private-by-default sharing -- see shared/CONTRACTS.md
   *  "Knowledge repositories"). */
  list(): Observable<Repository[]> {
    return this.http.get<Repository[]>(this.baseUrl);
  }

  get(repositoryId: string): Observable<Repository> {
    return this.http.get<Repository>(`${this.baseUrl}/${repositoryId}`);
  }

  create(payload: CreateRepositoryRequest): Observable<Repository> {
    return this.http.post<Repository>(this.baseUrl, payload);
  }

  remove(repositoryId: string): Observable<void> {
    return this.http.delete<void>(`${this.baseUrl}/${repositoryId}`);
  }

  grantAccess(repositoryId: string, userId: string): Observable<{ granted: true }> {
    return this.http.post<{ granted: true }>(`${this.baseUrl}/${repositoryId}/access`, {
      user_id: userId
    });
  }

  revokeAccess(repositoryId: string, userId: string): Observable<void> {
    return this.http.delete<void>(`${this.baseUrl}/${repositoryId}/access/${userId}`);
  }

  listAccess(repositoryId: string): Observable<RepositoryAccessGrant[]> {
    return this.http.get<RepositoryAccessGrant[]>(`${this.baseUrl}/${repositoryId}/access`);
  }

  // ---- Conversation <-> repository linking (M3) --------------------------

  listForConversation(conversationId: string): Observable<Repository[]> {
    return this.http.get<Repository[]>(
      `${environment.apiBaseUrl}/conversations/${conversationId}/repositories`
    );
  }

  linkToConversation(conversationId: string, repositoryId: string): Observable<void> {
    return this.http.post<void>(
      `${environment.apiBaseUrl}/conversations/${conversationId}/repositories`,
      { repository_id: repositoryId }
    );
  }

  unlinkFromConversation(conversationId: string, repositoryId: string): Observable<void> {
    return this.http.delete<void>(
      `${environment.apiBaseUrl}/conversations/${conversationId}/repositories/${repositoryId}`
    );
  }

  /** M8 "view original document" for a repository-owned citation -- see
   *  ConversationsService.downloadFile's identical rationale. */
  downloadFile(repositoryId: string, fileId: string): Observable<Blob> {
    return this.http.get(`${this.baseUrl}/${repositoryId}/files/${fileId}/download`, {
      responseType: 'blob'
    });
  }
}
