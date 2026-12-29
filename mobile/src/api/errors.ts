import { isAxiosError } from 'axios';

import { API_BASE_URL, API_URL_PROBLEM } from '../config';
import type { ApiErrorBody } from './types';

export interface AppError extends ApiErrorBody {
  /** Seconds to wait, when the server says so (RATE_LIMITED). */
  retryAfter?: number;
}

const MESSAGES: Record<string, string> = {
  NOT_REGISTERED: "This number isn't registered, please register through the hospital's WhatsApp",
  OTP_EXPIRED: 'This code has expired. Tap "Resend code" to get a new one.',
  OTP_LOCKED: 'Too many wrong attempts. Tap "Resend code" to get a new one.',
  UNAUTHORIZED: 'Session expired. Please sign in again.',
  NETWORK_ERROR: 'Cannot reach the server. Check your internet connection and try again.',
  INTERNAL_ERROR: 'Server error, please try again later.',
  SLOT_TAKEN: 'That time was just taken. Please choose another.',
  SLOT_IN_PAST: 'That time has already passed. Please choose another.',
  DOCTOR_UNAVAILABLE: 'The doctor is not available. Please choose another time or doctor.',
  FORBIDDEN_PATIENT: 'You do not have access to this patient. Please choose another patient.',
  ALREADY_CANCELLED: 'This appointment was already cancelled.',
  CANNOT_CANCEL: 'This appointment can no longer be cancelled.', // used by the app only
  CANNOT_RESCHEDULE: 'This appointment can no longer be rescheduled.',
};
const UNKNOWN_MESSAGE = 'Something went wrong. Please try again.';

export function messageFor(errorCode: string): string {
  return MESSAGES[errorCode] ?? UNKNOWN_MESSAGE;
}

/** For a build whose server address is missing or is not HTTPS: trying again cannot help. */
export function notConfiguredMessage(): string {
  const reason = API_URL_PROBLEM === 'not-https' ? 'is not secure (it must start with https://)' : 'is missing';
  return `This app is not set up correctly: the server address ${reason}. Please contact the hospital.`;
}

function networkError(): AppError {
  return { error_code: 'NETWORK_ERROR', message: MESSAGES.NETWORK_ERROR };
}

/** Turns any failure into an error_code and a message that can be shown to the user. */
export function toApiError(error: unknown): AppError {
  if (!API_BASE_URL) return { error_code: 'NOT_CONFIGURED', message: notConfiguredMessage() };
  if (isAxiosError(error)) {
    const response = error.response;
    if (!response) return networkError();

    const body = response.data as Partial<ApiErrorBody> | undefined;
    if (body?.error_code && body.message) {
      const { error_code, message } = body;
      if (error_code === 'RATE_LIMITED') return rateLimited(message);
      // Other codes, such as OTP_INVALID ("Incorrect code. 3 attempts left."), use the server's text.
      return { error_code, message: MESSAGES[error_code] ?? message };
    }
    // Answered by the tunnel or a proxy because the backend is down.
    if (response.status >= 502 || response.headers['ngrok-error-code']) return networkError();
    if (response.status === 500) return { error_code: 'INTERNAL_ERROR', message: MESSAGES.INTERNAL_ERROR };
  }
  return { error_code: 'UNKNOWN', message: UNKNOWN_MESSAGE };
}

function rateLimited(serverMessage: string): AppError {
  // The wait is only available as text: "Please wait 24 seconds before requesting a new code".
  const seconds = Number(/(\d+) seconds?/.exec(serverMessage)?.[1]);
  if (seconds > 0) {
    return { error_code: 'RATE_LIMITED', message: `Please wait ${seconds} seconds, then try again.`, retryAfter: seconds };
  }
  // The hourly limit: the server gives no exact time, but it counts the last 60 minutes.
  return { error_code: 'RATE_LIMITED', message: 'Too many codes requested. Try again in up to 1 hour.' };
}
