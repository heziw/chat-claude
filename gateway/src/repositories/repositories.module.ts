import { Module } from '@nestjs/common';
import { ConfigModule, ConfigService } from '@nestjs/config';
import { MulterModule } from '@nestjs/platform-express';
import { randomUUID } from 'crypto';
import * as fs from 'fs';
import { diskStorage } from 'multer';
import * as os from 'os';
import * as path from 'path';
import { AuthModule } from '../auth/auth.module';
import { ConversationsModule } from '../conversations/conversations.module';
import { ConversationRepositoriesController } from './conversation-repositories.controller';
import { RepositoriesController } from './repositories.controller';
import { RepositoriesService } from './repositories.service';
import { RepositoryFilesController } from './repository-files.controller';
import { RepositoryFilesService } from './repository-files.service';

@Module({
  imports: [
    AuthModule,
    ConversationsModule,
    // Same disk-storage multer config as FilesModule (conversation uploads)
    // -- mirrored rather than shared since the two modules have no common
    // dependency today and this keeps each module self-contained.
    MulterModule.registerAsync({
      imports: [ConfigModule],
      inject: [ConfigService],
      useFactory: (config: ConfigService) => {
        const uploadDir = config.get<string>('UPLOAD_TMP_DIR', os.tmpdir());
        fs.mkdirSync(uploadDir, { recursive: true });
        return {
          storage: diskStorage({
            destination: uploadDir,
            filename: (_req, file, callback) => {
              const ext = path.extname(file.originalname);
              callback(null, `${randomUUID()}${ext}`);
            },
          }),
          limits: {
            fileSize: Number(config.get<string>('MAX_UPLOAD_SIZE_BYTES', `${512 * 1024 * 1024}`)),
          },
        };
      },
    }),
  ],
  controllers: [RepositoriesController, RepositoryFilesController, ConversationRepositoriesController],
  providers: [RepositoriesService, RepositoryFilesService],
  exports: [RepositoriesService],
})
export class RepositoriesModule {}
