import { create, isAxiosError } from 'axios';

import { API_BASE_URL } from '../config';
import { clearTokens, getTokens, saveTokens } from '../storage/tokens';
import type { TokenPair } from './types';

declare module 'axios' {
  export interface AxiosRequestConfig {
    /** Set on the one retry after a token refresh. */
    _retried?: boolean;
  }
}

const options = {
  baseURL: API_BASE_URL,
  timeout: 20000,
  headers: { 'ngrok-skip-browser-warning': 'true' },
};

/** For signed-in calls. */
export const api = create(options);

/** No token and no 401 handling: OTP and refresh calls. */
export const publicApi = create(options);

let onSessionExpired: () => void = () => {};

/** AuthContext registers here to show Login when the session cannot be refreshed. */
export function setSessionExpiredHandler(handler: () => void): void {
  onSessionExpired = handler;
}

let refreshing: Promise<string | null> | null = null;

/**
 * Returns a new access token, or null when the session is over. Throws when the refresh itself
 * could not be completed (no connection, timeout, server error): the tokens are then kept.
 */
function refreshAccessToken(): Promise<string | null> {
  // Requests that fail during a refresh wait for the same promise. The server ends every session
  // when a refresh token is used twice, so there must never be two refreshes at once.
  refreshing ??= doRefresh().finally(() => {
    refreshing = null;
  });
  return refreshing;
}

/** The server ended the session: it refused the refresh token, or the phone has no patients any more. */
function isRejected(error: unknown): boolean {
  return (
    isAxiosError(error) &&
    (error.response?.status === 401 || ['UNAUTHORIZED', 'NOT_REGISTERED'].includes(error.response?.data?.error_code))
  );
}

async function doRefresh(): Promise<string | null> {
  const used = (await getTokens())?.refresh_token;
  let next: TokenPair | null = null;
  if (used) {
    try {
      next = (await publicApi.post<TokenPair>('/auth/refresh', { refresh_token: used })).data;
    } catch (error) {
      if (!isRejected(error)) throw error;
    }
  }
  // The user signed out (or in again) while the refresh was running: leave that state alone.
  if ((await getTokens())?.refresh_token !== used) return null;
  if (next) {
    await saveTokens(next);
    return next.access_token;
  }
  await clearTokens();
  onSessionExpired();
  return null;
}

api.interceptors.request.use(async (config) => {
  const tokens = await getTokens();
  if (tokens) config.headers.set('Authorization', `Bearer ${tokens.access_token}`);
  return config;
});

api.interceptors.response.use(undefined, async (error: unknown) => {
  if (!isAxiosError(error) || error.response?.status !== 401) throw error;
  const config = error.config;
  if (!config || config._retried) throw error;

  // Another request may have refreshed the token while this one was on its way.
  const current = (await getTokens())?.access_token;
  const sent = config.headers.get('Authorization');
  const alreadyRefreshed = !!current && sent !== `Bearer ${current}`;
  if (!alreadyRefreshed && !(await refreshAccessToken())) throw error;

  config._retried = true;
  return api.request(config);
});
