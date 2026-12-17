import { act, fireEvent, screen } from '@testing-library/react-native';
import { AxiosError, type AxiosAdapter, type AxiosResponse } from 'axios';
import { renderRouter } from 'expo-router/testing-library';
import * as SecureStore from 'expo-secure-store';

import { api } from '../api/client';
import { clearSelectedPatientId } from '../storage/selectedPatient';
import { clearTokens, getTokens, saveTokens } from '../storage/tokens';
import { routes } from '../testUtils/routes';

jest.mock('../config', () => ({ API_BASE_URL: 'https://api.test', DEV_BUILD: 'test' }));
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
jest.mock('expo-device', () => ({ isDevice: true }));

let mockExpoGo = false;
jest.mock('expo', () => ({ ...jest.requireActual('expo'), isRunningInExpoGo: () => mockExpoGo }));

/** The phone's notification system. */
const mockPhone = {
  permission: 'undetermined' as 'granted' | 'denied' | 'undetermined',
  answer: 'granted' as 'granted' | 'denied',
  token: 'ExponentPushToken[test-token-1]',
  asked: 0,
  tokenListener: null as null | (() => void),
  response: null as unknown,
};
jest.mock('expo-notifications', () => ({
  AndroidImportance: { HIGH: 4 },
  DEFAULT_ACTION_IDENTIFIER: 'expo.modules.notifications.actions.DEFAULT',
  setNotificationHandler: jest.fn(),
  setNotificationChannelAsync: jest.fn(async () => null),
  getPermissionsAsync: async () => ({ status: mockPhone.permission }),
  requestPermissionsAsync: async () => {
    mockPhone.asked += 1;
    mockPhone.permission = mockPhone.answer;
    return { status: mockPhone.permission };
  },
  getExpoPushTokenAsync: async () => ({ type: 'expo', data: mockPhone.token }),
  addPushTokenListener: (listener: () => void) => {
    mockPhone.tokenListener = listener;
    return { remove: () => (mockPhone.tokenListener = null) };
  },
  useLastNotificationResponse: () => mockPhone.response,
  clearLastNotificationResponse: () => (mockPhone.response = null),
}));

type Request = Parameters<AxiosAdapter>[0];

let serverEnabled: boolean;
let calls: string[];
let devices: string[];

function reply(request: Request, status: number, data: unknown): AxiosResponse {
  const response = { config: request, status, data, statusText: '', headers: {} } as AxiosResponse;
  if (status >= 400) throw new AxiosError('failed', undefined, request, null, response);
  return response;
}

const server: AxiosAdapter = async (request) => {
  const url = request.url ?? '';
  const body = request.data ? JSON.parse(request.data) : null;
  calls.push(`${request.method?.toUpperCase()} ${url}${body ? ' ' + JSON.stringify(body) : ''}`);
  if (url === '/account') {
    if (request.method === 'put' && 'notifications_enabled' in body) serverEnabled = body.notifications_enabled;
    return reply(request, 200, {
      phone_last4: '3210', language: 'en', can_edit_self: true, notifications_enabled: serverEnabled,
    });
  }
  if (url === '/devices') {
    devices = [...devices.filter((t) => t !== body.token), body.token];
    return reply(request, 204, '');
  }
  if (url.startsWith('/devices/')) {
    devices = devices.filter((t) => t !== decodeURIComponent(url.slice('/devices/'.length)));
    return reply(request, 204, '');
  }
  if (url === '/patients') {
    const patients = [{ id: 1, name: 'Owner', relationship: 'SELF', is_self: true }];
    return reply(request, 200, { primary_patient_id: 1, patients });
  }
  if (url === '/auth/logout') return reply(request, 204, '');
  if (url === '/hospital/config') return reply(request, 200, { name: 'Hospital', primary_color: '#000000', languages: [] });
  return reply(request, 200, []);
};

// renderRouter switches Jest to fake timers.
const settle = async () => {
  // Registering takes several steps after the screen is shown.
  for (let i = 0; i < 3; i++) await act(async () => void (await jest.advanceTimersByTimeAsync(1000)));
};
async function tap(name: string | RegExp) {
  await fireEvent.press(screen.getByRole('button', { name }));
  await settle();
}
async function open(initialUrl = '/') {
  await renderRouter(routes, { initialUrl });
  await settle();
}
const devicePosts = () => calls.filter((c) => c.startsWith('POST /devices'));

beforeEach(async () => {
  Object.assign(mockPhone, {
    permission: 'undetermined', answer: 'granted', token: 'ExponentPushToken[test-token-1]', asked: 0,
    tokenListener: null, response: null,
  });
  serverEnabled = true;
  calls = [];
  devices = [];
  api.defaults.adapter = server;
  await Promise.all(['push_prompt', 'push_token'].map((key) => SecureStore.deleteItemAsync(key)));
  await clearSelectedPatientId();
  await saveTokens({ access_token: 'a', refresh_token: 'r' });
});

afterEach(clearTokens);

test('after signing in the app explains, then asks, then registers the token', async () => {
  await open();
  expect(screen.getByText('Get reminders about your appointments')).toBeTruthy();
  expect(mockPhone.asked).toBe(0);

  await tap('Turn on');
  expect(mockPhone.asked).toBe(1);
  expect(devicePosts()).toEqual([
    'POST /devices {"token":"ExponentPushToken[test-token-1]","platform":"ios","device_id":"uuid-12345"}',
  ]);
  expect(screen.queryByText('Get reminders about your appointments')).toBeNull();
});

test('"Not now" is remembered', async () => {
  await open();
  await tap('Not now');
  expect(mockPhone.asked).toBe(0);
  expect(devicePosts()).toEqual([]);
  expect(await SecureStore.getItemAsync('push_prompt')).toBe('declined');
});

test('"no" on the phone question is remembered', async () => {
  mockPhone.answer = 'denied';
  await open();
  await tap('Turn on');
  expect(mockPhone.asked).toBe(1);
  expect(devicePosts()).toEqual([]);
  expect(await SecureStore.getItemAsync('push_prompt')).toBe('declined');
});

test('after a decline the app does not ask again', async () => {
  await SecureStore.setItemAsync('push_prompt', 'declined');
  await open(); // Android may still be able to ask: the app does not
  expect(screen.queryByText('Get reminders about your appointments')).toBeNull();
  expect(mockPhone.asked).toBe(0);
  expect(devicePosts()).toEqual([]);
});

test('allowed earlier: registers without asking; a new token replaces the old one', async () => {
  mockPhone.permission = 'granted';
  await open();
  expect(screen.queryByText('Get reminders about your appointments')).toBeNull();
  expect(devices).toEqual(['ExponentPushToken[test-token-1]']);

  mockPhone.token = 'ExponentPushToken[test-token-2]';
  await act(async () => mockPhone.tokenListener?.());
  await settle();
  expect(devices).toEqual(['ExponentPushToken[test-token-2]']);
  expect(calls).toContain('DELETE /devices/ExponentPushToken%5Btest-token-1%5D');
});

test('signing out removes the token from the server', async () => {
  mockPhone.permission = 'granted';
  await open('/profile');
  expect(devices).toHaveLength(1);
  await tap('Sign out');
  await tap('Yes, sign out');
  expect(devices).toEqual([]);
  expect(await getTokens()).toBeNull();
  const order = calls.filter((c) => c.startsWith('DELETE /devices') || c.startsWith('POST /auth/logout'));
  expect(order.map((c) => c.split(' ')[0])).toEqual(['DELETE', 'POST']); // while still signed in
});

test('switched off on the server: no question and no token', async () => {
  serverEnabled = false;
  await open();
  expect(screen.queryByText('Get reminders about your appointments')).toBeNull();
  expect(devicePosts()).toEqual([]);
});

test('the Profile switch saves the setting and removes or registers the token', async () => {
  mockPhone.permission = 'granted';
  await open('/profile');
  const toggle = () => screen.getByLabelText('Appointment notifications');
  expect(toggle().props.value).toBe(true);

  await act(async () => fireEvent(toggle(), 'valueChange', false));
  await settle();
  expect(calls).toContain('PUT /account {"notifications_enabled":false}');
  expect(devices).toEqual([]);
  expect(toggle().props.value).toBe(false);

  await act(async () => fireEvent(toggle(), 'valueChange', true));
  await settle();
  expect(calls).toContain('PUT /account {"notifications_enabled":true}');
  expect(devices).toEqual(['ExponentPushToken[test-token-1]']);
});

test('the switch asks the phone when notifications were never allowed', async () => {
  await SecureStore.setItemAsync('push_prompt', 'declined');
  await open('/profile');
  await act(async () => fireEvent(screen.getByLabelText('Appointment notifications'), 'valueChange', true));
  await settle();
  expect(mockPhone.asked).toBe(1);
  expect(devices).toEqual(['ExponentPushToken[test-token-1]']);
});

function tapped(data: object) {
  return {
    actionIdentifier: 'expo.modules.notifications.actions.DEFAULT',
    notification: { request: { identifier: 'n-1', content: { data } } },
  };
}

test('a tapped notification opens the booking', async () => {
  mockPhone.permission = 'granted';
  mockPhone.response = tapped({ type: 'APPOINTMENT_REMINDER', booking_id: 'APT90001' });
  await open();
  expect(calls).toContain('GET /appointments/APT90001');
  expect(mockPhone.response).toBeNull(); // not opened again after signing in again
});

test('a tapped notification without a booking opens My Appointments', async () => {
  mockPhone.permission = 'granted';
  mockPhone.response = tapped({ type: 'BOOKING_CONFIRMED', booking_id: '../../x' });
  await open();
  expect(screen.getAllByText('My Appointments').length).toBeGreaterThan(0);
  expect(calls.some((c) => c.startsWith('GET /appointments/'))).toBe(false);
});

test('Expo Go: expo-notifications is not loaded and nothing crashes', () => {
  jest.isolateModules(() => {
    mockExpoGo = true;
    const required = jest.fn();
    jest.doMock('expo-notifications', () => {
      required();
      return {};
    });
    // eslint-disable-next-line @typescript-eslint/no-require-imports
    const push = require('../notifications/push');
    expect(push.pushSupported()).toBe(false);
    expect(push.notifications()).toBeNull();
    expect(push.onTokenChange(() => {})).toEqual(expect.any(Function));
    expect(required).not.toHaveBeenCalled();
  });
  mockExpoGo = false;
});
