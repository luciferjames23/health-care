import { AxiosError, type AxiosAdapter, type AxiosResponse } from 'axios';

import { clearTokens, getTokens, saveTokens } from '../../storage/tokens';
import { api, publicApi, setSessionExpiredHandler } from '../client';
import { toApiError } from '../errors';

jest.mock('../../config', () => ({ API_BASE_URL: 'https://api.test' }));
jest.mock('expo-secure-store', () => {
  const store = new Map<string, string>();
  return {
    getItemAsync: async (key: string) => store.get(key) ?? null,
    setItemAsync: async (key: string, value: string) => void store.set(key, value),
    deleteItemAsync: async (key: string) => void store.delete(key),
  };
});

const OLD = { access_token: 'old-access', refresh_token: 'old-refresh' };
const NEW = { access_token: 'new-access', refresh_token: 'new-refresh' };
const onExpired = jest.fn();

function reply(config: Parameters<AxiosAdapter>[0], status: number, data: unknown): AxiosResponse {
  const response = { config, status, data, statusText: '', headers: {} } as AxiosResponse;
  if (status >= 400) throw new AxiosError('failed', undefined, config, null, response);
  return response;
}

// The API accepts only the new access token.
const apiAdapter = jest.fn<ReturnType<AxiosAdapter>, Parameters<AxiosAdapter>>(async (config) =>
  config.headers.get('Authorization') === `Bearer ${NEW.access_token}`
    ? reply(config, 200, { ok: true })
    : reply(config, 401, { error_code: 'UNAUTHORIZED', message: 'Please sign in again' }),
);
const refreshAdapter = jest.fn<ReturnType<AxiosAdapter>, Parameters<AxiosAdapter>>();

beforeEach(async () => {
  jest.clearAllMocks();
  refreshAdapter.mockReset();
  api.defaults.adapter = apiAdapter;
  publicApi.defaults.adapter = refreshAdapter;
  setSessionExpiredHandler(onExpired);
  await clearTokens();
  await saveTokens(OLD);
});

test('concurrent 401s share one refresh, save the rotated tokens and are retried', async () => {
  refreshAdapter.mockImplementation(async (config) => reply(config, 200, { ...NEW, expires_in: 1800 }));

  const results = await Promise.all([api.get('/a'), api.get('/b'), api.get('/c')]);

  expect(results.map((r) => r.status)).toEqual([200, 200, 200]);
  expect(refreshAdapter).toHaveBeenCalledTimes(1);
  expect(await getTokens()).toEqual(NEW);
  expect(onExpired).not.toHaveBeenCalled();
});

test.each([
  [401, 'UNAUTHORIZED'],
  [404, 'NOT_REGISTERED'], // the phone has no active patients any more
])('a refresh rejected with %i %s clears the tokens and signs out', async (status, error_code) => {
  refreshAdapter.mockImplementation(async (config) => reply(config, status, { error_code, message: 'x' }));

  await expect(api.get('/a')).rejects.toMatchObject({ response: { status: 401 } });

  expect(await getTokens()).toBeNull();
  expect(onExpired).toHaveBeenCalledTimes(1);
});

test.each([
  ['network error', AxiosError.ERR_NETWORK],
  ['timeout', AxiosError.ECONNABORTED],
])('a %s during refresh keeps the tokens and rejects only that request', async (_name, code) => {
  refreshAdapter.mockImplementationOnce(async (config) => {
    throw new AxiosError('failed', code, config);
  });

  const error = await api.get('/a').catch((e: unknown) => e);

  expect(toApiError(error)).toMatchObject({
    error_code: 'NETWORK_ERROR',
    message: 'Cannot reach the server. Check your internet connection and try again.',
  });
  expect(await getTokens()).toEqual(OLD);
  expect(onExpired).not.toHaveBeenCalled();

  // Back online: the next request refreshes and succeeds.
  refreshAdapter.mockImplementation(async (config) => reply(config, 200, { ...NEW, expires_in: 1800 }));
  expect((await api.get('/a')).status).toBe(200);
});

test('a server error during refresh keeps the tokens', async () => {
  refreshAdapter.mockImplementation(async (config) => reply(config, 500, { error_code: 'INTERNAL_ERROR', message: 'x' }));

  await expect(api.get('/a')).rejects.toMatchObject({ response: { status: 500 } });

  expect(await getTokens()).toEqual(OLD);
  expect(onExpired).not.toHaveBeenCalled();
});
