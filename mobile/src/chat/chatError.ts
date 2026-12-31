import { isAxiosError } from 'axios';

import { appError, toApiError, type AppError } from '../api/errors';

/** Like toApiError, with the messages for a failed chat message. */
export function toChatError(error: unknown): AppError {
  const general = toApiError(error);
  const response = isAxiosError(error) ? error.response : undefined;
  const code = general.error_code;
  if (code === 'CHAT_FAILED' && response?.status === 409) {
    // Here the server explains why, e.g. that the chat can do less for this family member.
    const text = String(response.data.message);
    if (text.startsWith('For this family member')) return appError(code, 'chatFamilyLimited');
    if (text.startsWith('Please wait')) return appError(code, 'chatWait');
    return { error_code: code, message: text };
  }
  // Without a number of seconds, the general text is about sign-in codes.
  if (code === 'RATE_LIMITED' && !general.retryAfter) return appError(code, 'chatTooMany');
  return general;
}
