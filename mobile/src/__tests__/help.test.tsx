import { act, fireEvent, screen, within } from '@testing-library/react-native';
import { AxiosError, type AxiosAdapter, type AxiosResponse } from 'axios';
import { renderRouter } from 'expo-router/testing-library';
import * as SecureStore from 'expo-secure-store';
import { Alert, Linking } from 'react-native';

import { api } from '../api/client';
import { phoneNumber } from '../hospital/contact';
import { clearSelectedPatientId } from '../storage/selectedPatient';
import { clearTokens, saveTokens } from '../storage/tokens';
import { routes } from '../testUtils/routes';

jest.mock('../config', () => ({ API_BASE_URL: 'https://api.test', DEV_BUILD: 'test' }));
jest.mock('@expo/vector-icons/Ionicons', () => 'Icon');
jest.mock('expo-crypto', () => ({ randomUUID: () => 'uuid-12345' }));
jest.mock('expo-secure-store', () => {
  const store = new Map<string, string>();
  return {
    getItemAsync: async (key: string) => store.get(key) ?? null,
    setItemAsync: async (key: string, value: string) => void store.set(key, value),
    deleteItemAsync: async (key: string) => void store.delete(key),
  };
});

type Request = Parameters<AxiosAdapter>[0];

const BASIC = { name: 'Hospital', primary_color: '#000000', languages: [] };
const FULL = {
  ...BASIC,
  emergency_phone: '044 0000 0002',
  support_phone: '+910000000001',
  address: '1 Example Street',
  map_url: 'https://maps.example.org/?q=1',
  visiting_hours: '4 to 7 pm',
  opd_hours: '9 am to 5 pm',
  facilities: ['Pharmacy', 'Laboratory'],
};
const EMPTY = {
  ...BASIC, emergency_phone: null, support_phone: '', address: ' ', map_url: null, visiting_hours: null,
  opd_hours: null, facilities: [],
};

let config: object;
let offline: boolean;
let requests: unknown[];
let refuse: { status: number; error_code: string } | null;
let chatCards: object[];
const openURL = jest.spyOn(Linking, 'openURL');
const alert = jest.spyOn(Alert, 'alert');

function reply(request: Request, status: number, data: unknown): AxiosResponse {
  const response = { config: request, status, data, statusText: '', headers: {} } as AxiosResponse;
  if (status >= 400) throw new AxiosError('failed', undefined, request, null, response);
  return response;
}

const server: AxiosAdapter = async (request) => {
  const url = request.url ?? '';
  if (offline) throw new AxiosError('failed', AxiosError.ERR_NETWORK, request);
  if (url === '/hospital/config') return reply(request, 200, config);
  if (url === '/account') return reply(request, 200, { phone_last4: '3210', language: 'en', can_edit_self: true });
  if (url === '/patients') {
    const patients = [
      { id: 1, name: 'Owner', relationship: 'SELF', is_self: true },
      { id: 2, name: 'Child', relationship: 'SON', is_self: false },
    ];
    return reply(request, 200, { primary_patient_id: 1, patients });
  }
  if (url === '/callbacks') {
    requests.push(JSON.parse(request.data));
    if (refuse) return reply(request, refuse.status, { error_code: refuse.error_code, message: 'server text' });
    return reply(request, 201, { id: 1, patient_id: 1, preferred_time: 'NOW', status: 'NEW' });
  }
  if (url === '/chat/messages') {
    const body = { text: 'Answer', quick_replies: [], attachments: [], cards: chatCards };
    return reply(request, 200, { reply: body, intent: 'X' });
  }
  return reply(request, 200, []);
};

// renderRouter switches Jest to fake timers.
const settle = () => act(async () => void (await jest.advanceTimersByTimeAsync(1000)));
async function tap(name: string | RegExp) {
  await fireEvent.press(screen.getByRole('button', { name }));
  await settle();
}
async function open(initialUrl: string) {
  await renderRouter(routes, { initialUrl });
  await settle();
}

beforeEach(async () => {
  config = FULL;
  offline = false;
  requests = [];
  refuse = null;
  chatCards = [];
  openURL.mockReset().mockResolvedValue(undefined);
  alert.mockReset().mockImplementation(() => {});
  api.defaults.adapter = server;
  await Promise.all(['hospital_config', 'hospital_emergency_phone'].map((key) => SecureStore.deleteItemAsync(key)));
  await clearSelectedPatientId();
  await saveTokens({ access_token: 'a', refresh_token: 'r' });
});

afterEach(clearTokens);

// ── emergency ──

test.each(['/', '/chat', '/help'])('Emergency on %s asks first, then opens the dialler', async (url) => {
  await open(url);
  await tap('Emergency');
  expect(screen.getByText('Call the hospital emergency number now?')).toBeTruthy();
  expect(screen.getAllByText('044 0000 0002').length).toBeGreaterThan(0);

  await tap('Cancel');
  expect(screen.queryByText('Call now')).toBeNull();
  expect(openURL).not.toHaveBeenCalled();

  await tap('Emergency');
  await tap('Call now');
  expect(openURL.mock.calls).toEqual([['tel:04400000002']]);
  expect(screen.queryByText('Call now')).toBeNull();
});

test('without a hospital number it is 112', async () => {
  config = EMPTY;
  await open('/');
  await tap('Emergency');
  expect(screen.getByText('Call your local emergency number')).toBeTruthy();
  expect(screen.getByText('112')).toBeTruthy();
  await tap('Call now');
  expect(openURL.mock.calls).toEqual([['tel:112']]);
});

test('offline: the saved number, also when only that could be saved, and 112 when there is none', async () => {
  const shown = async (number: string) => {
    await open('/');
    await tap('Emergency');
    expect(screen.getByText(number)).toBeTruthy();
    await screen.unmount();
  };
  await shown('044 0000 0002'); // saves the details
  offline = true;
  await shown('044 0000 0002');
  await SecureStore.deleteItemAsync('hospital_config');
  await shown('044 0000 0002');
  await SecureStore.deleteItemAsync('hospital_emergency_phone');
  await shown('112');
});

test('a phone that cannot open the dialler shows the number', async () => {
  openURL.mockRejectedValue(new Error('no dialler'));
  await open('/');
  await tap('Emergency');
  await tap('Call now');
  expect(alert).toHaveBeenCalledWith('The phone app could not be opened. Please dial 044 0000 0002.');
});

test.each([undefined, null, '', '  ', 'undefined', '+91XXXXXXXXXX', '--', '1'])('%p is not a number', (value) => {
  expect(phoneNumber(value)).toBeNull();
});

// ── Help ──

test('Help opens from the Home header and shows everything', async () => {
  await open('/');
  expect(screen.queryByRole('tab', { name: /help/i })).toBeNull();
  await tap('Help');
  expect(screen).toHavePathname('/help');
  for (const text of ['1 Example Street', '9 am to 5 pm', '4 to 7 pm', 'Pharmacy\nLaboratory', 'Emergency number']) {
    expect(screen.getByText(text)).toBeTruthy();
  }
  await tap('Open in Maps');
  await tap(/^Call front desk/);
  expect(openURL.mock.calls).toEqual([['https://maps.example.org/?q=1'], ['tel:+910000000001']]);
  await tap('Ask in chat');
  expect(screen).toHavePathname('/chat');
});

test('missing details are hidden', async () => {
  config = EMPTY;
  await open('/help');
  const labels = ['Address', 'OPD hours', 'Visiting hours', 'Facilities', 'Front desk', 'Emergency number'];
  for (const text of [...labels, /undefined|null/, 'Open in Maps', 'Call front desk']) {
    expect(screen.queryByText(text)).toBeNull();
  }
  expect(screen.getByText('No hospital information is available yet.')).toBeTruthy();
  expect(screen.getByRole('button', { name: 'Request a call back' })).toBeTruthy();
});

// ── call back ──

test('a call back is requested', async () => {
  await open('/help');
  await tap('Request a call back');
  expect(screen.getByText('Do not write medical details here')).toBeTruthy();
  const note = screen.getByLabelText('Short note');
  expect(note.props.maxLength).toBe(200);
  await tap('Child');
  await tap('Evening');
  await fireEvent.changeText(note, ' About a bill ');
  await tap('Send request');

  expect(requests).toEqual([{ patient_id: 2, preferred_time: 'EVENING', note: 'About a bill' }]);
  expect(screen).toHavePathname('/help');
  expect(screen.getByText('Your request is saved. The front desk will call you back.')).toBeTruthy();
});

test('the limit is explained, and the form stays', async () => {
  refuse = { status: 429, error_code: 'RATE_LIMITED' };
  await open('/help/callback');
  await tap('Send request');
  expect(requests).toEqual([{ patient_id: 1, preferred_time: 'NOW' }]);
  expect(screen.getByText(/^You can ask for 3 calls per hour/)).toBeTruthy();
  expect(screen.getByRole('button', { name: 'Send request' })).toBeEnabled();
});

// ── chat cards ──

test('the cards in the chat call, open the map and open Help', async () => {
  const call = { kind: 'call', title: 'Call now', target: '112' };
  chatCards = [
    { type: 'contact', title: 'Emergency card', emergency: true, rows: [], links: [call] },
    {
      type: 'contact',
      title: 'Hospital information',
      rows: [{ label: 'Address', value: '1 Example Street' }, { label: 'Front desk', value: '' }],
      links: [
        { kind: 'map', title: 'Open in Maps', target: 'https://maps.example.org/' },
        { kind: 'call', title: 'Broken', target: 'undefined' },
        { kind: 'help', title: 'More' },
      ],
    },
  ];
  await open('/chat');
  await fireEvent.changeText(screen.getByLabelText('Message'), 'a');
  await tap('Send');
  expect(within(screen.getByTestId('chat-scroll')).queryByText('Front desk')).toBeNull();
  expect(screen.queryByText('Broken')).toBeNull();
  await tap('Call now');
  await tap('Open in Maps');
  expect(openURL.mock.calls).toEqual([['tel:112'], ['https://maps.example.org/']]);
  await tap('More');
  expect(screen).toHavePathname('/help');
});
