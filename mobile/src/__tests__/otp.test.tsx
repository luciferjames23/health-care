import { act, fireEvent, screen } from '@testing-library/react-native';
import { renderRouter } from 'expo-router/testing-library';

import { AxiosError, type AxiosAdapter, type AxiosResponse } from 'axios';

import { api, publicApi } from '../api/client';
import { saveTokens } from '../storage/tokens';
import { routes } from '../testUtils/routes';

jest.mock('../config', () => ({ API_BASE_URL: 'https://api.test' }));
jest.mock('@expo/vector-icons/Ionicons', () => 'Icon');
jest.mock('expo-crypto', () => ({ randomUUID: () => 'test-uuid' }));
jest.mock('expo-secure-store', () => {
  const store = new Map<string, string>();
  return {
    getItemAsync: async (key: string) => store.get(key) ?? null,
    setItemAsync: async (key: string, value: string) => void store.set(key, value),
    deleteItemAsync: async (key: string) => void store.delete(key),
  };
});

// renderRouter switches Jest to fake timers.
const settle = () => act(async () => void (await jest.advanceTimersByTimeAsync(500)));

async function open(initialUrl: string) {
  await renderRouter(routes, { initialUrl });
  await settle();
}

async function signOut() {
  for (const name of ['Open profile', 'Sign out', 'Yes, sign out']) {
    await fireEvent.press(screen.getByRole('button', { name }));
    await settle();
  }
}

test.each(['/otp', '/otp?phone=%2B919876543210'])('%s without all params redirects to the phone screen', async (url) => {
  await open(url);
  expect(screen.getByLabelText('Mobile number')).toBeTruthy();
  expect(screen.queryByLabelText('6-digit code')).toBeNull();
});

test('a session ended by the server opens the phone screen and says why', async () => {
  const unauthorized: AxiosAdapter = async (config) => {
    const data = { error_code: 'UNAUTHORIZED', message: 'x' };
    throw new AxiosError('failed', undefined, config, null, { config, status: 401, data, statusText: '', headers: {} } as AxiosResponse);
  };
  api.defaults.adapter = unauthorized;
  publicApi.defaults.adapter = unauthorized;
  await saveTokens({ access_token: 'old', refresh_token: 'old-refresh' });

  await open('/');

  expect(screen.getByLabelText('Mobile number')).toBeTruthy();
  expect(screen.getByText(/^Session expired/)).toBeTruthy();
});

test('an answer that arrives after signing out does not say that the session expired', async () => {
  let answer = () => {};
  api.defaults.adapter = (config) => {
    const response = { config, status: 200, data: null, statusText: '', headers: {} } as AxiosResponse;
    if (config.url !== '/patients') return Promise.resolve(response);
    return new Promise((_, reject) => {
      answer = () => reject(new AxiosError('failed', undefined, config, null, { ...response, status: 401 }));
    });
  };
  await saveTokens({ access_token: 'a', refresh_token: 'r' });
  await open('/');
  await signOut();
  await settle();
  expect(screen.getByLabelText('Mobile number')).toBeTruthy();

  await act(async () => answer());
  await settle();
  expect(screen.queryByText(/^Session expired/)).toBeNull();
});

test('editing the number removes the previous server error', async () => {
  publicApi.defaults.adapter = async (config) => {
    const data = { error_code: 'NOT_REGISTERED', message: 'x' };
    throw new AxiosError('failed', undefined, config, null, { config, status: 404, data, statusText: '', headers: {} } as AxiosResponse);
  };
  await open('/');
  await fireEvent.changeText(screen.getByLabelText('Mobile number'), '9876543210');
  await fireEvent.press(screen.getByText('Send code'));
  await settle();
  expect(screen.getByText(/isn't registered/)).toBeTruthy();

  await fireEvent.changeText(screen.getByLabelText('Mobile number'), '9876543211');
  expect(screen.queryByText(/isn't registered/)).toBeNull();
});

test('a signed-out start opens the phone screen; code, sign in and sign out work from there', async () => {
  jest.spyOn(publicApi, 'post').mockImplementation(async (url) =>
    url === '/auth/otp/request'
      ? { data: { expires_in: 300, resend_after: 30 } }
      : { data: { access_token: 'a', refresh_token: 'r', patients: [{ id: 1, name: 'Test Patient', relationship: 'SELF' }] } },
  );
  jest.spyOn(api, 'get').mockResolvedValue({ data: { name: 'Hospital', primary_color: '#000000', languages: [] } });
  jest.spyOn(api, 'post').mockResolvedValue({ data: null });

  await open('/');
  await fireEvent.changeText(screen.getByLabelText('Mobile number'), '9876543210');
  await fireEvent.press(screen.getByText('Send code'));
  await settle();

  expect(screen.getByLabelText('6-digit code')).toBeTruthy();
  expect(screen.getByText(/Code expires in/)).toBeTruthy();
  expect(screen.getByText(/Resend code in/)).toBeTruthy();
  expect(screen.getByText('Back')).toBeTruthy();

  await fireEvent.changeText(screen.getByLabelText('6-digit code'), '123456');
  await fireEvent.press(screen.getByText('Verify'));
  await settle();
  expect(screen.getByText('Test Patient - SELF')).toBeTruthy();

  await signOut();
  await settle();
  expect(screen.getByLabelText('Mobile number')).toBeTruthy();
});
