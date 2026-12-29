import { ChangeDetectionStrategy, Component, OnInit, computed, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { RouterLink } from '@angular/router';
import { AuthService } from '../../../core/services/auth.service';
import { RepositoriesService } from '../../../core/services/repositories.service';
import { Repository, RepositoryAccessGrant } from '../../../core/models';

@Component({
  selector: 'app-repositories-list',
  standalone: true,
  imports: [FormsModule, RouterLink],
  templateUrl: './repositories-list.component.html',
  styleUrl: './repositories-list.component.scss',
  changeDetection: ChangeDetectionStrategy.Eager
})
export class RepositoriesListComponent implements OnInit {
  readonly repositories = signal<Repository[]>([]);
  readonly isLoading = signal(false);
  readonly errorMessage = signal<string | null>(null);

  readonly currentUserId = computed(() => this.auth.currentUser()?.id ?? '');

  // ---- Create form ----
  readonly newName = signal('');
  readonly newDescription = signal('');
  readonly isCreating = signal(false);

  // ---- Sharing panel (one open at a time, same pattern as chat's citation/reasoning toggles) ----
  readonly expandedShareId = signal<string | null>(null);
  readonly accessGrants = signal<RepositoryAccessGrant[]>([]);
  readonly shareUserId = signal('');
  readonly shareError = signal<string | null>(null);

  constructor(
    private readonly repositoriesService: RepositoriesService,
    private readonly auth: AuthService
  ) {}

  ngOnInit(): void {
    this.load();
  }

  private load(): void {
    this.isLoading.set(true);
    this.repositoriesService.list().subscribe({
      next: (items) => {
        this.repositories.set(items);
        this.isLoading.set(false);
      },
      error: () => {
        this.errorMessage.set('טעינת רשימת המאגרים נכשלה');
        this.isLoading.set(false);
      }
    });
  }

  isOwner(repository: Repository): boolean {
    return repository.created_by === this.currentUserId();
  }

  createRepository(): void {
    const name = this.newName().trim();
    if (!name || this.isCreating()) return;

    this.isCreating.set(true);
    this.repositoriesService
      .create({ name, description: this.newDescription().trim() || undefined })
      .subscribe({
        next: (repository) => {
          this.repositories.update((list) => [repository, ...list]);
          this.newName.set('');
          this.newDescription.set('');
          this.isCreating.set(false);
        },
        error: () => {
          this.errorMessage.set('יצירת מאגר נכשלה');
          this.isCreating.set(false);
        }
      });
  }

  removeRepository(repository: Repository): void {
    this.repositoriesService.remove(repository.id).subscribe({
      next: () => {
        this.repositories.update((list) => list.filter((r) => r.id !== repository.id));
      },
      error: () => {
        this.errorMessage.set(`מחיקת "${repository.name}" נכשלה`);
      }
    });
  }

  toggleSharePanel(repository: Repository): void {
    this.shareError.set(null);
    this.expandedShareId.update((current) => {
      if (current === repository.id) return null;
      this.loadAccessGrants(repository.id);
      return repository.id;
    });
  }

  private loadAccessGrants(repositoryId: string): void {
    this.accessGrants.set([]);
    this.repositoriesService.listAccess(repositoryId).subscribe({
      next: (grants) => this.accessGrants.set(grants),
      error: () => this.shareError.set('טעינת רשימת השיתוף נכשלה')
    });
  }

  grantAccess(repository: Repository): void {
    const userId = this.shareUserId().trim();
    if (!userId) return;
    this.shareError.set(null);
    this.repositoriesService.grantAccess(repository.id, userId).subscribe({
      next: () => {
        this.shareUserId.set('');
        this.loadAccessGrants(repository.id);
      },
      error: () => this.shareError.set('שיתוף נכשל (ודא שמזהה המשתמש תקין)')
    });
  }

  revokeAccess(repository: Repository, userId: string): void {
    this.repositoriesService.revokeAccess(repository.id, userId).subscribe({
      next: () => this.loadAccessGrants(repository.id),
      error: () => this.shareError.set('ביטול שיתוף נכשל')
    });
  }

  formatCreatedAt(iso: string): string {
    try {
      return new Date(iso).toLocaleString('he-IL', {
        day: '2-digit',
        month: '2-digit',
        year: 'numeric'
      });
    } catch {
      return iso;
    }
  }
}
