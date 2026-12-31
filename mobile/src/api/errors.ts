import { isAxiosError } from 'axios';

import { API_BASE_URL, API_URL_PROBLEM } from '../config';
import { translate, type TextKey, type Translate } from '../i18n/strings';
import { MAX_DEPENDENTS } from '../patients/limits';
import type { ApiErrorBody } from './types';

export interface AppError extends ApiErrorBody {
  /** The translated text to show, with its values. Without it only the server's own text is known. */
  key?: TextKey;
  values?: Record<string, string | number>;
  /** Seconds to wait, when the server says so (RATE_LIMITED). */
  retryAfter?: number;
}

const TEXTS: Record<string, TextKey> = {
  NOT_REGISTERED: 'errorNotRegistered',
  OTP_EXPIRED: 'errorCodeExpired',
  OTP_LOCKED: 'errorCodeLocked',
  OTP_INVALID: 'errorCodeWrong',
  UNAUTHORIZED: 'sessionExpired',
  NETWORK_ERROR: 'registrationOffline',
  INTERNAL_ERROR: 'errorServer',
  SLOT_TAKEN: 'errorSlotTaken',
  SLOT_IN_PAST: 'errorSlotPast',
  DOCTOR_UNAVAILABLE: 'errorDoctorUnavailable',
  FORBIDDEN_PATIENT: 'errorForbiddenPatient',
  ALREADY_CANCELLED: 'errorAlreadyCancelled',
  CANNOT_CANCEL: 'errorCannotCancel', // used by the app only
  CANNOT_RESCHEDULE: 'errorCannotReschedule',
  NOT_FOUND: 'errorNotFound',
  VALIDATION_ERROR: 'registrationInvalid',
  DUPLICATE_PATIENT: 'alreadyAdded',
  DEPENDENT_LIMIT: 'familyLimit',
  SELF_EDIT_DISABLED: 'onlyHospitalCanChange',
  RECORD_INACTIVE: 'recordInactive',
  CHAT_FAILED: 'chatUnavailable',
};

/** Texts of the server that say more than their code. */
const SERVER_TEXTS: Record<string, TextKey> = {
  "This person is already the account's main patient": 'alreadyAdded',
  'You cannot access this appointment': 'errorForbiddenAppointment',
};

export function errorKey(errorCode: string): TextKey {
  return TEXTS[errorCode] ?? 'errorUnknown';
}

/** `message` is the text in English: screens show errorText, which follows the language. */
export function appError(error_code: string, key: TextKey, values?: AppError['values']): AppError {
  return { error_code, message: translate('en', key, values), key, values };
}

/** The error in the language of the app. */
export function errorText(error: AppError, t: Translate): string {
  return error.key ? t(error.key, error.values) : error.message;
}

/** For a build whose server address is missing or is not HTTPS: trying again cannot help. */
export function notConfiguredKey(): TextKey {
  return API_URL_PROBLEM === 'not-https' ? 'notSetUpNotSecure' : 'notSetUpMissing';
}

const networkError = () => appError('NETWORK_ERROR', TEXTS.NETWORK_ERROR);

/** Turns any failure into an error_code and a text that can be shown to the user. */
export function toApiError(error: unknown): AppError {
  if (!API_BASE_URL) return appError('NOT_CONFIGURED', notConfiguredKey());
  if (isAxiosError(error)) {
    const response = error.response;
    if (!response) return networkError();

    const body = response.data as Partial<ApiErrorBody> | undefined;
    if (body?.error_code && body.message) return fromServer(body.error_code, body.message);
    // Answered by the tunnel or a proxy because the backend is down.
    if (response.status >= 502 || response.headers['ngrok-error-code']) return networkError();
    if (response.status === 500) return appError('INTERNAL_ERROR', TEXTS.INTERNAL_ERROR);
  }
  return appError('UNKNOWN', 'errorUnknown');
}

function fromServer(error_code: string, message: string): AppError {
  if (error_code === 'RATE_LIMITED') return rateLimited(message);
  if (error_code === 'OTP_INVALID') {
    // The number is only available as text: "Incorrect code. 3 attempts left."
    const count = /(\d+) attempts? left/.exec(message)?.[1];
    if (count) return appError(error_code, 'errorCodeWrongLeft', { count });
  }
  const key = SERVER_TEXTS[message] ?? TEXTS[error_code];
  // A code that this version of the app does not know: only the server can explain it.
  return key ? appError(error_code, key, { max: MAX_DEPENDENTS }) : { error_code, message };
}

function rateLimited(serverMessage: string): AppError {
  // The wait is only available as text: "Please wait 24 seconds before requesting a new code".
  const seconds = Number(/(\d+) seconds?/.exec(serverMessage)?.[1]);
  if (seconds > 0) return { ...appError('RATE_LIMITED', 'errorWaitSeconds', { seconds }), retryAfter: seconds };
  // The hourly limit: the server gives no exact time, but it counts the last 60 minutes.
  return appError('RATE_LIMITED', 'errorTooManyCodes');
}
