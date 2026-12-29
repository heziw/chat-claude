import { IsObject, IsOptional, IsString, MaxLength } from 'class-validator';

export class CreateRepositoryDto {
  @IsString()
  @MaxLength(255)
  name!: string;

  @IsOptional()
  @IsString()
  description?: string;

  /** {"post_steps": [...]} -- see shared/CONTRACTS.md "Knowledge
   *  repositories". Defaults to {} (no optional pipeline steps) when
   *  omitted. */
  @IsOptional()
  @IsObject()
  pipeline_config?: Record<string, unknown>;
}
