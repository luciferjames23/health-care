import { isAxiosError } from 'axios';
import { Directory, File, Paths } from 'expo-file-system';
import { getContentUriAsync } from 'expo-file-system/legacy';
import { startActivityAsync } from 'expo-intent-launcher';
import { isAvailableAsync, shareAsync } from 'expo-sharing';
import { Platform } from 'react-native';

import { api } from '../api/client';
import { toApiError, type AppError } from '../api/errors';
import type { ChatAttachment } from '../api/types';
import { getTokens } from '../storage/tokens';

const PDF = 'application/pdf';
const READ_PERMISSION = 1; // Intent.FLAG_GRANT_READ_URI_PERMISSION
const NOT_DOWNLOADED: AppError = {
  error_code: 'DOWNLOAD_FAILED',
  message: 'The file could not be downloaded, please try again',
};
const NO_PDF_READER: AppError = {
  error_code: 'CANNOT_OPEN',
  message: 'Install a PDF reader such as Google Drive or Adobe Acrobat Reader to open this file.',
};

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

/** A tunnel or a proxy can answer with a web page instead of the file. */
const isPdf = (content: ArrayBuffer) => String.fromCharCode(...new Uint8Array(content).subarray(0, 4)) === '%PDF';

/** Saves the file in the app's own folder, in place of the previous one. */
export async function downloadFile({ type, url, name }: ChatAttachment): Promise<Downloaded> {
  let content: ArrayBuffer;
  try {
    const response = await api.get<ArrayBuffer>(url, { responseType: 'arraybuffer', timeout: 60000 });
    content = response.data;
    if (type === PDF && (response.status !== 200 || !isPdf(content))) return { error: NOT_DOWNLOADED };
  } catch (e) {
    // The error body is binary here, so its code cannot be read.
    if (isAxiosError(e) && e.response?.status === 404) {
      return { error: { error_code: 'NOT_FOUND', message: 'This file link has expired. Please ask for the file again.' } };
    }
    const error = toApiError(e);
    return { error: type === PDF && error.error_code !== 'NETWORK_ERROR' ? NOT_DOWNLOADED : error };
  }
  try {
    // Signed out during the download: the files were deleted already, so this one must not be saved.
    if (!(await getTokens())) return { error: NOT_DOWNLOADED };
    deleteChatFiles();
    folder().create({ intermediates: true });
    const file = new File(folder(), name);
    file.write(new Uint8Array(content));
    return { file };
  } catch {
    return { error: { error_code: 'CANNOT_SAVE', message: 'The file cannot be saved on this phone.' } };
  }
}

/** Shows the PDF in another app on Android, and in Quick Look on iOS. Throws when that is not possible. */
async function viewPdf(file: File): Promise<void> {
  if (Platform.OS === 'android') {
    // Other apps cannot read a file:// address.
    const data = await getContentUriAsync(file.uri);
    await startActivityAsync('android.intent.action.VIEW', { data, flags: READ_PERMISSION, type: PDF });
  } else await File.preview(file, { mimeType: PDF, title: file.name });
}

/** Downloads a PDF and opens it, or lets the user choose where to send it. Returns the error to show, if any. */
export async function openPdf(attachment: ChatAttachment): Promise<AppError | null> {
  const { file, error } = await downloadFile(attachment);
  if (!file) return error ?? null;
  try {
    await viewPdf(file);
    return null;
  } catch {
    // No app for PDFs, or the phone does not say which apps there are: the share sheet still works.
  }
  try {
    if (!(await isAvailableAsync())) return NO_PDF_READER;
    await shareAsync(file.uri, { mimeType: PDF, UTI: 'com.adobe.pdf', dialogTitle: attachment.name });
    return null;
  } catch {
    return NO_PDF_READER;
  }
}
