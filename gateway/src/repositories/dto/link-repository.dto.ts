import { IsString, IsUUID } from 'class-validator';

export class LinkRepositoryDto {
  @IsString()
  @IsUUID()
  repository_id!: string;
}
