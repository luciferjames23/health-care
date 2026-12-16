import { isAxiosError } from 'axios';

import { toApiError, type AppError } from '../api/errors';

/** Like toApiError, with the messages for a failed chat message. */
export function toChatError(error: unknown): AppError {
  const appError = toApiError(error);
  const response = isAxiosError(error) ? error.response : undefined;
  switch (appError.error_code) {
    case 'CHAT_FAILED':
      // With 409 the server explains why, e.g. that this family member cannot use the chat.
      return response?.status === 409
        ? appError
        : { ...appError, message: 'The assistant is unavailable, try again' };
    case 'FORBIDDEN_PATIENT':
      // Also the answer to a booking number of someone else, so the server's text is clearer.
      return { ...appError, message: response?.data.message ?? appError.message };
    case 'RATE_LIMITED':
      // Without a number of seconds, the general text is about sign-in codes.
      return appError.retryAfter
        ? appError
        : { ...appError, message: 'Too many messages. Please wait a few minutes, then try again.' };
    default:
      return appError;
  }
}
