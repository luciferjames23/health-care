import { act, screen } from '@testing-library/react-native';
import type { AxiosAdapter, AxiosResponse } from 'axios';
import { renderRouter } from 'expo-router/testing-library';

import { api } from '../api/client';
import { clearTokens, saveTokens } from '../storage/tokens';
import { routes } from '../testUtils/routes';

jest.mock('../config', () => ({ API_BASE_URL: 'https://api.test', API_URL_STATUS: 'api.test', DEV_BUILD: 'test-build' }));
jest.mock('@expo/vector-icons/Ionicons', () => 'Icon');
jest.mock('@react-native-community/datetimepicker', () => 'DatePicker');
jest.mock('expo-crypto', () => ({ randomUUID: () => 'uuid-12345' }));
jest.mock('expo-secure-store', () => {
  const store = new Map<string, string>();
  return {
    getItemAsync: async (key: string) => store.get(key) ?? null,
    setItemAsync: async (key: string, value: string) => void store.set(key, value),
    deleteItemAsync: async (key: string) => void store.delete(key),
  };
});

const DEBUG = /Build|build|Last request|API URL|Reload patients/;
const globals = globalThis as unknown as { __DEV__: boolean };

const ANSWERS: Record<string, unknown> = {
  '/hospital/config': { name: 'Hospital', primary_color: '#0F766E', languages: [] },
  '/account': { phone_last4: '3210', language: 'en', can_edit_self: true },
  '/patients': { primary_patient_id: 1, patients: [{ id: 1, name: 'Owner', relationship: 'SELF', is_self: true }] },
};
const server: AxiosAdapter = async (config) =>
  ({ config, status: 200, data: ANSWERS[config.url ?? ''] ?? [], statusText: '', headers: {} }) as AxiosResponse;

async function open(initialUrl: string, signedIn: boolean, dev: boolean) {
  globals.__DEV__ = dev;
  api.defaults.adapter = server;
  if (signedIn) await saveTokens({ access_token: 'a', refresh_token: 'r' });
  await renderRouter(routes, { initialUrl });
  await act(async () => void (await jest.advanceTimersByTimeAsync(2000)));
}

afterEach(async () => {
  globals.__DEV__ = true;
  await clearTokens();
});

const SCREENS: [string, boolean][] = [['/', true], ['/chat', true], ['/profile', true], ['/login', false]];

test.each(SCREENS)('%s has its debug lines in development', async (url, signedIn) => {
  await open(url, signedIn, true);
  expect(screen.queryAllByText(DEBUG).length).toBeGreaterThan(0);
});

test.each(SCREENS)('%s has no debug or build line in a release build', async (url, signedIn) => {
  await open(url, signedIn, false);
  expect(screen.getAllByText(url === '/login' ? 'Send code' : /./).length).toBeGreaterThan(0);
  expect(screen.queryAllByText(DEBUG)).toEqual([]);
});
