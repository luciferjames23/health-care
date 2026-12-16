import { isAxiosError } from 'axios';
import { Directory, File, Paths } from 'expo-file-system';

import { api } from '../api/client';
import { toApiError, type AppError } from '../api/errors';
import type { ChatAttachment } from '../api/types';

const folder = () => new Directory(Paths.cache, 'chat-files');

/** Medical files must not stay on the phone longer than needed: called before each file and at sign-out. */
export function deleteChatFiles(): void {
  try {
    if (folder().exists) folder().delete();
  } catch {
    // Nothing to do: the system also empties the cache.
  }
}

interface Downloaded {
  file?: File;
  error?: AppError;
}

/** Saves the file in the app's own folder, in place of the previous one. */
export async function downloadFile({ url, name }: ChatAttachment): Promise<Downloaded> {
  let content: ArrayBuffer;
  try {
    content = (await api.get<ArrayBuffer>(url, { responseType: 'arraybuffer', timeout: 60000 })).data;
  } catch (e) {
    // The error body is binary here, so its code cannot be read.
    if (isAxiosError(e) && e.response?.status === 404) {
      return { error: { error_code: 'NOT_FOUND', message: 'This file link has expired. Please ask for the file again.' } };
    }
    return { error: toApiError(e) };
  }
  try {
    deleteChatFiles();
    folder().create({ intermediates: true });
    const file = new File(folder(), name);
    file.write(new Uint8Array(content));
    return { file };
  } catch {
    return { error: { error_code: 'CANNOT_SAVE', message: 'The file cannot be saved on this phone.' } };
  }
}

/** Downloads a file and shows it in the phone's viewer. Returns the error to show, if any. */
export async function openFile(attachment: ChatAttachment): Promise<AppError | null> {
  const { file, error } = await downloadFile(attachment);
  if (!file) return error ?? null;
  try {
    await File.preview(file, { mimeType: attachment.type, title: attachment.name });
    return null;
  } catch {
    return { error_code: 'CANNOT_OPEN', message: 'No app on this phone can open this file.' };
  }
}
