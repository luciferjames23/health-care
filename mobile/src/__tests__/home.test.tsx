import { act, fireEvent, screen, within } from '@testing-library/react-native';
import { AxiosError, type AxiosAdapter, type AxiosResponse } from 'axios';
import { router } from 'expo-router';
import { renderRouter } from 'expo-router/testing-library';
import * as SecureStore from 'expo-secure-store';
import { Linking } from 'react-native';

import { api, publicApi } from '../api/client';
import type { Appointment, ChatLanguage, HospitalConfig } from '../api/types';
import { nearDay, timeUntil } from '../formatDate';
import { greetingKey } from '../home/Greeting';
import { columns } from '../home/QuickActions';
import { translate, type TextKey } from '../i18n/strings';
import { firstName } from '../patients/family';
import { clearLanguage, forgetLastLanguage } from '../storage/chatLanguage';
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

type Request = Parameters<AxiosAdapter>[0];

function reply(config: Request, status: number, data: unknown): AxiosResponse {
  const response = { config, status, data, statusText: '', headers: {} } as AxiosResponse;
  if (status >= 400) throw new AxiosError('failed', undefined, config, null, response);
  return response;
}

const OFFLINE = 'Cannot reach the server. Check your internet connection and try again.';
const PATIENTS = [
  { id: 1, name: 'Mrs. Asha Rao', relationship: 'SELF', is_self: true },
  { id: 2, name: 'Kavya Rao', relationship: 'DAUGHTER', is_self: false },
];
const HOSPITAL: HospitalConfig = {
  name: 'Example Hospital', primary_color: '#1D4ED8', languages: [], logo_url: 'https://example.org/logo.png',
  support_phone: '044 0000 0001', address: '1 Example Street', opd_hours: '9 am to 5 pm', map_url: 'https://maps.example.org/',
};
const appointment = (id: string, change: Partial<Appointment> = {}): Appointment => ({
  booking_id: id, patient_id: 1, patient_name: 'Asha Rao', doctor_id: 7, doctor_name: 'Dr. Test', department: 'Cardiology',
  date: '2026-12-18', time: '17:30', status: 'CONFIRMED', can_cancel: true, can_reschedule: true, ...change,
});

let hospital: HospitalConfig;
let coming: Record<number, Appointment[]>;
let offline: (url: string) => boolean;
let language: ChatLanguage;
let calls: string[];
let messages: unknown[];
let history: () => Promise<unknown>;
const openURL = jest.spyOn(Linking, 'openURL');

const server: AxiosAdapter = async (config) => {
  const url = config.url ?? '';
  calls.push(url);
  if (offline(url)) throw new AxiosError('failed', AxiosError.ERR_NETWORK, config);
  if (url === '/hospital/config') return reply(config, 200, hospital);
  if (url === '/account') return reply(config, 200, { phone_last4: '3210', language, can_edit_self: true });
  if (url === '/patients') return reply(config, 200, { primary_patient_id: 1, patients: PATIENTS });
  const list = /^\/appointments\?patient_id=(\d)&scope=upcoming$/.exec(url);
  if (list) return reply(config, 200, coming[Number(list[1])] ?? []);
  if (url.startsWith('/appointments/')) return reply(config, 200, appointment('APT1'));
  if (url.startsWith('/chat/history')) return reply(config, 200, await history());
  if (url === '/chat/messages') {
    messages.push(JSON.parse(config.data));
    return reply(config, 200, { reply: { text: 'Answer', quick_replies: [], attachments: [] }, intent: 'X' });
  }
  return reply(config, 200, []);
};

// renderRouter switches Jest to fake timers.
const settle = () => act(async () => void (await jest.advanceTimersByTimeAsync(1000)));
async function tap(name: string | RegExp, index = 0) {
  await fireEvent.press(screen.getAllByRole('button', { name })[index]);
  await settle();
}
async function open() {
  await renderRouter(routes, { initialUrl: '/' });
  await settle();
}
const goTo = async (path: '/' | '/chat') => {
  await act(async () => router.navigate(path));
  await settle();
};
const count = (url: string) => calls.filter((call) => call.startsWith(url)).length;
const pull = () => act(async () => {
  const done = screen.getByTestId('home-scroll').props.refreshControl.props.onRefresh();
  await jest.advanceTimersByTimeAsync(1000);
  await done;
});

beforeEach(async () => {
  hospital = HOSPITAL;
  coming = { 1: [appointment('APT1'), appointment('APT2', { doctor_name: 'Dr. Later' })] };
  offline = () => false;
  language = 'en';
  calls = [];
  messages = [];
  history = async () => [];
  openURL.mockReset().mockResolvedValue(undefined);
  api.defaults.adapter = server;
  await Promise.all(['hospital_config', 'hospital_emergency_phone'].map((key) => SecureStore.deleteItemAsync(key)));
  await clearLanguage();
  await forgetLastLanguage();
  await clearSelectedPatientId();
  await saveTokens({ access_token: 'a', refresh_token: 'r' });
});

afterEach(clearTokens);

// ── top ──

test('the top has the logo, the name of the hospital, a greeting and the buttons', async () => {
  await open();
  expect(screen.getByText('Example Hospital')).toBeTruthy();
  expect(screen.getByTestId('hospital-logo').props.source).toEqual({ uri: 'https://example.org/logo.png' });
  expect(screen.getByText(/^Good (morning|afternoon|evening), Asha$/)).toBeTruthy();
  for (const name of ['Change patient', 'Open profile', 'Emergency']) {
    expect(screen.getByRole('button', { name })).toBeTruthy();
    // Not in the part that scrolls.
    expect(within(screen.getByTestId('home-scroll')).queryByRole('button', { name })).toBeNull();
  }
});

test('a logo that cannot be loaded, or is not https, becomes the initial of the hospital', async () => {
  await open();
  await fireEvent(screen.getByTestId('hospital-logo'), 'error');
  expect(screen.queryByTestId('hospital-logo')).toBeNull();
  expect(screen.getByText('E', { includeHiddenElements: true })).toBeTruthy();
  await screen.unmount();
  hospital = { ...HOSPITAL, logo_url: 'http://example.org/logo.png' };
  await open();
  expect(screen.queryByTestId('hospital-logo')).toBeNull();
  expect(screen.getByText('E', { includeHiddenElements: true })).toBeTruthy();
});

test('the greeting follows the clock, and the name is the first name', () => {
  expect([0, 11, 12, 16, 17, 23].map(greetingKey)).toEqual([
    'goodMorning', 'goodMorning', 'goodAfternoon', 'goodAfternoon', 'goodEvening', 'goodEvening',
  ]);
  expect(['Mrs. Asha Rao', 'Asha', 'S. Kumar', 'Dr.'].map(firstName)).toEqual(['Asha', 'Asha', 'S Kumar', 'Dr.']);
});

// ── next appointment ──

test('the next appointment is the soonest one, with Reschedule and Call', async () => {
  await open();
  const card = within(screen.getByTestId('next-appointment'));
  for (const text of ['Fri 18 Dec', '5:30 pm', 'Dr. Test', 'Cardiology', 'Confirmed']) expect(card.getByText(text)).toBeTruthy();
  expect(screen.queryByText('Dr. Later')).toBeNull();
  expect(screen.queryByText(/^For /)).toBeNull(); // the account holder's own

  await tap('Call');
  expect(openURL.mock.calls).toEqual([['tel:04400000001']]);
  await tap('Reschedule');
  expect(screen).toHavePathname('/appointments/reschedule/APT1');
  await act(async () => router.back());
  await settle();
  expect(screen).toHavePathname('/appointments');
});

test('a tap on the next appointment opens it', async () => {
  await open();
  await fireEvent.press(screen.getByTestId('next-appointment'));
  await settle();
  expect(screen).toHavePathname('/appointments/APT1');
});

test('no Reschedule when the server does not allow it, and no Call or Directions without a number or a map', async () => {
  hospital = { ...HOSPITAL, support_phone: null, map_url: null };
  coming = { 1: [appointment('APT1', { can_reschedule: false })] };
  await open();
  expect(screen.getByText('Dr. Test')).toBeTruthy();
  for (const name of ['Reschedule', 'Call', 'Directions']) expect(screen.queryByRole('button', { name })).toBeNull();
});

test('without an appointment there is a way to book one', async () => {
  coming = {};
  await open();
  expect(screen.getByText('No upcoming appointments.')).toBeTruthy();
  await tap('Book an appointment');
  expect(screen).toHavePathname('/book');
});

test('another patient has another next appointment', async () => {
  coming[2] = [appointment('APT9', { doctor_name: 'Dr. Child' })];
  await open();
  await tap('Change patient');
  await fireEvent.press(screen.getByRole('radio', { name: 'Kavya Rao' }));
  await settle();
  expect(screen.getByText('Dr. Child')).toBeTruthy();
  expect(screen.getByText('For Kavya Rao')).toBeTruthy();
  expect(screen.queryByText('Dr. Test')).toBeNull();
  expect(screen.getByText(/, Asha$/)).toBeTruthy(); // the owner is still the one who is greeted
});

test('it loads again when the user comes back', async () => {
  await open();
  const before = count('/appointments?');
  await goTo('/chat');
  coming = {};
  await goTo('/');
  expect(count('/appointments?')).toBe(before + 1);
  expect(screen.getByText('No upcoming appointments.')).toBeTruthy();
});

test('Directions opens the map of the hospital', async () => {
  await open();
  await tap('Directions');
  expect(openURL.mock.calls).toEqual([['https://maps.example.org/']]);
});

const en = (key: TextKey, values?: Record<string, string | number>) => translate('en', key, values);

test('Today and Tomorrow are those of the hospital, not of the phone', () => {
  const day = (now: string, date = '2026-12-18') => nearDay(en, date, new Date(now));
  expect(day('2026-12-17T18:30:00Z')).toBe('Today'); // midnight in India
  expect(day('2026-12-17T18:29:00Z')).toBe('Tomorrow');
  expect(day('2026-12-18T18:30:00Z')).toBeNull();
  expect(day('2026-12-16T12:00:00Z')).toBeNull();
  expect(day('2026-12-31T12:00:00Z', '2027-01-01')).toBe('Tomorrow');
  expect(day('2026-12-18T12:00:00Z', 'soon')).toBeNull();
});

test('the time until the appointment is there from 3 hours before', () => {
  const at = (now: string) => timeUntil(en, '2026-12-18', '17:30', new Date(`2026-12-18T${now}+05:30`));
  expect(['14:29:00', '14:30:00', '15:31:00', '16:00:00', '16:30:00', '16:31:00', '17:29:30', '17:30:00', '18:00:00'].map(at)).toEqual([
    null, 'in 3 hours', 'in 1 hour', 'in 1 hour', 'in 1 hour', 'in 59 min', 'in 1 min', null, null,
  ]);
});

test('the card has the badges, and they follow the clock', async () => {
  const start = new Date(Date.now() + 330 * 60_000 + 61 * 60_000).toISOString();
  coming = { 1: [appointment('APT1', { date: start.slice(0, 10), time: start.slice(11, 16) })] };
  await open();
  expect(screen.getByText(/^(Today|Tomorrow)$/)).toBeTruthy();
  expect(screen.getByText('in 1 hour')).toBeTruthy();
  await act(async () => void (await jest.advanceTimersByTimeAsync(3 * 60_000)));
  expect(screen.getByText(/^in 5\d min$/)).toBeTruthy();
});

// ── search ──

test('a symptom opens the chat, which sends it once', async () => {
  await open();
  const box = screen.getByLabelText('Search doctor or symptom');
  expect(screen.getByRole('button', { name: 'Search' })).toBeDisabled();
  await fireEvent.changeText(box, '  I have a fever ');
  await fireEvent(box, 'submitEditing');
  await settle();
  expect(screen).toHavePathname('/chat');
  expect(messages).toEqual([{ patient_id: 1, text: 'I have a fever', language: 'en' }]);
  expect(screen.getByText('Answer')).toBeTruthy();

  await goTo('/');
  expect(screen.getByLabelText('Search doctor or symptom').props.value).toBe('');
  await goTo('/chat');
  expect(messages).toHaveLength(1);
});

test('the address of the chat cannot send a message', async () => {
  await renderRouter(routes, { initialUrl: '/chat?text=hello&patientId=1&quickReplyId=x' });
  await settle();
  expect(messages).toEqual([]);
});

test('a search keeps what was being typed in the chat', async () => {
  await open();
  await goTo('/chat');
  await fireEvent.changeText(screen.getByLabelText('Message'), 'my draft');
  await goTo('/');
  await fireEvent.changeText(screen.getByLabelText('Search doctor or symptom'), 'cough');
  await tap('Search');
  expect(messages).toEqual([{ patient_id: 1, text: 'cough', language: 'en' }]);
  expect(screen.getByLabelText('Message').props.value).toBe('my draft');
});

test('a question is never sent for another patient', async () => {
  let finish = (_: unknown[]) => {};
  history = () => new Promise((resolve) => (finish = resolve));
  await open();
  await fireEvent.changeText(screen.getByLabelText('Search doctor or symptom'), 'cough');
  await tap('Search'); // waits for the history
  expect(messages).toEqual([]);
  history = async () => [];
  await tap('Change patient', -1 + screen.getAllByRole('button', { name: 'Change patient' }).length);
  await fireEvent.press(screen.getAllByRole('radio', { name: 'Kavya Rao' }).at(-1)!);
  await settle();
  await act(async () => finish([]));
  await settle();
  expect(messages).toEqual([]);
});

// ── quick actions ──

test('the tiles have as many columns as their labels allow', () => {
  expect((['en', 'hi', 'ur', 'ta', 'ml'] as const).map((code) => columns(code, 360, 1))).toEqual([2, 2, 2, 1, 1]);
  expect(columns('ur', 412, 1)).toBe(4);
  expect(columns('en', 600, 1)).toBe(4);
  expect(columns('en', 360, 2)).toBe(1);
});

test.each([
  ['Book appointment', '/book'], ['Appointments', '/appointments'], ['Find a doctor', '/book/doctors'],
  ['Ask the assistant', '/chat'], ['Hospital info', '/help'], ['Talk to staff', '/help'],
])('%s opens %s', async (name, path) => {
  await open();
  await fireEvent.press(within(screen.getByTestId('home-scroll')).getByRole('button', { name }));
  await settle();
  expect(screen).toHavePathname(path);
  expect(messages).toEqual([]);
});

test.each([['Health records', 'rec_menu_1'], ['Bills', 'bl_bills_1']])('%s asks the chat for them', async (name, id) => {
  await open();
  await tap(name);
  expect(screen).toHavePathname('/chat');
  expect(messages).toEqual([{ patient_id: 1, quick_reply_id: id, language: 'en' }]);
  expect(screen.getAllByText(name).length).toBeGreaterThan(0);
});

// ── hospital ──

test('the hospital card has the address, the hours, Call and the map', async () => {
  await open();
  for (const text of ['1 Example Street', '9 am to 5 pm']) expect(screen.getByText(text)).toBeTruthy();
  await tap('Open in Maps');
  await tap('Call', 1);
  expect(openURL.mock.calls).toEqual([['https://maps.example.org/'], ['tel:04400000001']]);
});

test('a hospital without details has no empty card', async () => {
  hospital = { name: 'Example Hospital', primary_color: '#1D4ED8', languages: [] };
  await open();
  expect(screen.queryByText('Hospital information')).toBeNull();
});

// ── loading, errors, refreshing ──

test('while loading there are skeletons and no error', async () => {
  api.defaults.adapter = () => new Promise(() => {});
  await open();
  expect(screen.getAllByRole('progressbar', { name: 'Loading' }).length).toBe(2);
  expect(screen.queryByText('Try again')).toBeNull();
});

test('offline: one banner; Try again loads everything', async () => {
  offline = () => true;
  await open();
  expect(screen.getAllByText(OFFLINE)).toHaveLength(1);
  expect(screen.queryByRole('progressbar', { name: 'Loading' })).toBeNull();
  expect(await getTokens()).not.toBeNull();

  offline = () => false;
  await tap('Try again');
  expect(screen.queryByText(OFFLINE)).toBeNull();
  for (const text of ['Example Hospital', 'Dr. Test', '1 Example Street']) expect(screen.getByText(text)).toBeTruthy();
});

test('pull to refresh loads everything again; what is there stays when it fails', async () => {
  await open();
  const before = ['/patients', '/appointments?', '/hospital/config'].map(count);
  await pull();
  expect(['/patients', '/appointments?', '/hospital/config'].map(count)).toEqual(before.map((n) => n + 1));

  offline = () => true;
  await pull();
  expect(screen.getAllByText(OFFLINE)).toHaveLength(1);
  expect(screen.getByText('Dr. Test')).toBeTruthy();
  expect(screen.getByTestId('home-scroll').props.refreshControl.props.refreshing).toBe(false);
});

test('a 401 refreshes the session and retries', async () => {
  await open();
  const refresh = jest.fn(async (config: Request) =>
    reply(config, 200, { access_token: 'new', refresh_token: 'new-refresh', expires_in: 1800 }),
  );
  publicApi.defaults.adapter = refresh;
  api.defaults.adapter = async (config) =>
    config.headers.get('Authorization') === 'Bearer new' ? server(config) : reply(config, 401, { error_code: 'UNAUTHORIZED', message: 'x' });
  await pull();
  expect(refresh).toHaveBeenCalledTimes(1);
  expect(screen.getByText('Dr. Test')).toBeTruthy();
  expect(screen.queryByText('Try again')).toBeNull();
});

test('a rejected refresh asks to sign in again', async () => {
  await open();
  const reject = async (config: Request) => reply(config, 401, { error_code: 'UNAUTHORIZED', message: 'x' });
  publicApi.defaults.adapter = reject;
  api.defaults.adapter = reject;
  await pull();
  expect(screen.getByText(/^Session expired/)).toBeTruthy();
  expect(await getTokens()).toBeNull();
});

// ── languages ──

test.each(['ta', 'hi', 'te', 'ml', 'kn', 'ur'] as const)('Home is in %s', async (code) => {
  language = code;
  await open();
  const labels: TextKey[] = [
    'nextAppointment', 'quickActions', 'bookAppointment', 'findDoctor', 'askTheAssistant', 'healthRecords', 'bills', 'hospitalInfo',
    'talkToStaff', 'openInMaps', 'reschedule',
  ];
  for (const key of labels) expect(screen.getAllByText(translate(code, key)).length).toBeGreaterThan(0);
  expect(screen.getByTestId('direction')).toHaveStyle({ direction: code === 'ur' ? 'rtl' : 'ltr' });
});
