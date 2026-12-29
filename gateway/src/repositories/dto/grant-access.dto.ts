import { IsString, IsUUID } from 'class-validator';

export class GrantAccessDto {
  @IsString()
  @IsUUID()
  user_id!: string;
}
