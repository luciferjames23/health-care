import { act, fireEvent, screen } from '@testing-library/react-native';
import { AxiosError, type AxiosAdapter, type AxiosResponse } from 'axios';
import { router } from 'expo-router';
import { renderRouter } from 'expo-router/testing-library';
import { Platform } from 'react-native';

import { api } from '../api/client';
import type { ChatLanguage } from '../api/types';
import { deleteChatFiles } from '../chat/openFile';
import { translate } from '../i18n/strings';
import { getChatLanguage, saveChatLanguage } from '../storage/chatLanguage';
import { clearSelectedPatientId } from '../storage/selectedPatient';
import { clearTokens, saveTokens } from '../storage/tokens';
import chatCards from '../testUtils/chatCards.json';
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

const mockFiles = { written: [] as unknown[], previewed: [] as unknown[], deleted: 0, exists: false };
const mockView = jest.fn();
const mockShare = jest.fn();
const mockCanShare = jest.fn();
jest.mock('expo-intent-launcher', () => ({ startActivityAsync: async (...args: unknown[]) => mockView(...args) }));
jest.mock('expo-sharing', () => ({
  isAvailableAsync: async () => mockCanShare(),
  shareAsync: async (...args: unknown[]) => mockShare(...args),
}));
jest.mock('expo-file-system/legacy', () => ({
  getContentUriAsync: async (uri: string) => uri.replace('file:///', 'content://'),
}));
jest.mock('expo-file-system', () => ({
  Paths: { cache: 'cache' },
  Directory: class {
    get exists() {
      return mockFiles.exists;
    }
    create() {
      mockFiles.exists = true;
    }
    delete() {
      mockFiles.exists = false;
      mockFiles.deleted += 1;
    }
  },
  File: class {
    static async preview(file: { name: string }, options: unknown) {
      mockFiles.previewed.push([file.name, options]);
    }
    name: string;
    constructor(...parts: string[]) {
      this.name = parts[1];
    }
    get uri() {
      return `file:///cache/${this.name}`;
    }
    write(content: Uint8Array) {
      mockFiles.written.push([this.name, content.length]);
    }
  },
}));

type Request = Parameters<AxiosAdapter>[0];
type Answer = (config: Request) => Promise<AxiosResponse>;

function reply(config: Request, status: number, data: unknown): AxiosResponse {
  const response = { config, status, data, statusText: '', headers: {} } as AxiosResponse;
  if (status >= 400) throw new AxiosError('failed', undefined, config, null, response);
  return response;
}
const fail =
  (status: number, error_code: string, message = 'server text'): Answer =>
  async (config) =>
    reply(config, status, { error_code, message });
const offline: Answer = async (config) => {
  throw new AxiosError('failed', AxiosError.ERR_NETWORK, config);
};
const answer =
  (text: string, quick_replies: { id: string; title: string }[] = [], more: object = {}): Answer =>
  async (config) =>
    reply(config, 200, { reply: { text, quick_replies, attachments: [], ...more }, intent: 'GREETING' });

const PATIENTS = [
  { id: 1, name: 'Owner', relationship: 'SELF', is_self: true },
  { id: 2, name: 'Child', relationship: 'SON', is_self: false },
];
const CHIPS = [
  { id: 'btn_a', title: 'Timings' },
  { id: 'btn_b', title: 'Location' },
];
const HISTORY: Record<string, unknown[]> = {
  '1': [
    { id: 1, role: 'user', text: 'Old question', created_at: '2026-12-15T09:05:00.123456' },
    { id: 2, role: 'assistant', text: 'Old answer', created_at: '2026-12-15T09:06:00.123456' },
  ],
  '2': [{ id: 3, role: 'assistant', text: 'Answer for child', created_at: null }],
};

/** Answers to the next messages, in order. */
let answers: Answer[];
let historyAnswers: Answer[];
let sent: unknown[];
let histories: string[];
let fileAnswers: Answer[];

const server: Answer = async (config) => {
  const url = config.url ?? '';
  if (url === '/patients') return reply(config, 200, { primary_patient_id: 1, patients: PATIENTS });
  if (url === '/chat/messages') {
    sent.push(JSON.parse(config.data));
    return (answers.shift() ?? answer('Default answer'))(config);
  }
  if (url === '/chat/files/link') return (fileAnswers.shift() ?? offline)(config);
  if (url === '/doctors/7') return reply(config, 200, { id: 7, name: 'Dr. Test', department: 'Cardiology', department_id: 3 });
  if (url === '/departments') return reply(config, 200, [{ id: 3, name: 'Cardiology' }]);
  const patient = /^\/chat\/history\?patient_id=(\d+)&limit=50$/.exec(url)?.[1];
  if (patient) {
    histories.push(patient);
    return (historyAnswers.shift() ?? (async (c: Request) => reply(c, 200, HISTORY[patient])))(config);
  }
  return reply(config, 404, { error_code: 'NOT_FOUND', message: url });
};

// renderRouter switches Jest to fake timers.
const settle = () => act(async () => void (await jest.advanceTimersByTimeAsync(1000)));
async function press(element: Parameters<typeof fireEvent.press>[0]) {
  await fireEvent.press(element);
  await settle();
}
const button = (name: string) => screen.getByRole('button', { name });
const tap = (name: string) => press(button(name));
const input = (code: ChatLanguage = 'en') => screen.getByLabelText(translate(code, 'message'));
const type = (text: string, code?: ChatLanguage) => fireEvent.changeText(input(code), text);
async function send(text: string, code: ChatLanguage = 'en') {
  await type(text, code);
  await tap(translate(code, 'send'));
}
async function switchTo(name: string) {
  await press(screen.getAllByRole('button', { name: 'Change patient' })[0]);
  await press(screen.getByRole('radio', { name }));
}
/** An answer that waits until `finish` is called. */
function delayed(result: Answer) {
  let release = () => {};
  const gate = new Promise<void>((resolve) => (release = resolve));
  const waiting: Answer = async (config) => {
    await gate;
    return result(config);
  };
  const finish = async () => {
    release();
    await settle();
  };
  return { waiting, finish };
}

async function open() {
  await renderRouter(routes, { initialUrl: '/chat' });
  await settle();
}

beforeEach(async () => {
  answers = [];
  historyAnswers = [];
  sent = [];
  histories = [];
  fileAnswers = [];
  mockView.mockReset();
  mockShare.mockReset();
  mockCanShare.mockReset().mockReturnValue(true);
  Object.assign(mockFiles, { written: [], previewed: [], deleted: 0, exists: false });
  api.defaults.adapter = server;
  await clearSelectedPatientId();
  await saveChatLanguage('en');
  await saveTokens({ access_token: 'test', refresh_token: 'test' });
});

test('loads the history, oldest first, with times', async () => {
  await open();
  expect(histories).toEqual(['1']);
  expect(screen.getAllByText(/^Old/).map((node) => node.props.children)).toEqual(['Old question', 'Old answer']);
  expect(screen.getByText('9:05 am')).toBeTruthy();
  expect(screen.getByText('9:06 am')).toBeTruthy();
});

test('a history that fails to load can be loaded again', async () => {
  historyAnswers = [offline];
  await open();
  expect(screen.getByText('Cannot reach the server. Check your internet connection and try again.')).toBeTruthy();
  await tap('Try again');
  expect(screen.getByText('Old answer')).toBeTruthy();
  expect(screen.queryByText('Cannot reach the server. Check your internet connection and try again.')).toBeNull();
});

test('sends text once, shows it as pending with moving dots, then the reply', async () => {
  const { waiting, finish } = delayed(answer('Hello there'));
  answers = [waiting];
  await open();
  await type('  Hi  ');
  const sendButton = button('Send');
  await act(async () => {
    // Two taps before the screen can update.
    void fireEvent.press(sendButton);
    void fireEvent.press(sendButton);
  });
  await settle();

  expect(screen.getByText('Hi')).toBeTruthy();
  expect(screen.getByText('Sending...')).toBeTruthy();
  expect(screen.getByLabelText('typing...')).toBeTruthy();
  expect(button('Send')).toBeDisabled();
  expect(input().props.value).toBe('');

  await finish();
  expect(screen.getByText('Hello there')).toBeTruthy();
  expect(screen.queryByLabelText('typing...')).toBeNull();
  expect(screen.queryByText('Sending...')).toBeNull();
  expect(button('Send')).toBeDisabled(); // the box is empty
  await type('  ');
  expect(button('Send')).toBeDisabled();
  await type('Next');
  expect(button('Send')).toBeEnabled();
  expect(sent).toEqual([{ patient_id: 1, text: 'Hi', language: 'en' }]);
});

test('a quick reply sends its id, shows its title, and the chips disappear', async () => {
  answers = [answer('Choose one', CHIPS), answer('Open 9 to 5')];
  await open();
  await send('Hi');
  expect(button('Location')).toBeTruthy();
  await tap('Timings');

  expect(sent[1]).toEqual({ patient_id: 1, quick_reply_id: 'btn_a', language: 'en' });
  expect(screen.getByText('Timings')).toBeTruthy();
  expect(screen.getByText('Open 9 to 5')).toBeTruthy();
  expect(screen.queryByRole('button', { name: 'Timings' })).toBeNull();
  expect(screen.queryByRole('button', { name: 'Location' })).toBeNull();
});

test('CHAT_FAILED keeps the message with a Retry that sends it again', async () => {
  answers = [fail(502, 'CHAT_FAILED'), answer('Now it works')];
  await open();
  await send('Hi');
  expect(screen.getByText('The assistant is unavailable, try again')).toBeTruthy();
  await tap('Retry');

  expect(sent).toEqual([sent[0], sent[0]]);
  expect(screen.getAllByText('Hi')).toHaveLength(1);
  expect(screen.getByText('Now it works')).toBeTruthy();
  expect(screen.queryByRole('button', { name: 'Retry' })).toBeNull();
});

test('Retry of a failed quick reply sends its id again', async () => {
  answers = [answer('Choose one', CHIPS), fail(502, 'CHAT_FAILED')];
  await open();
  await send('Hi');
  await tap('Timings');
  await tap('Retry');
  expect(sent[2]).toEqual({ patient_id: 1, quick_reply_id: 'btn_a', language: 'en' });
});

test('CHAT_FAILED with 409 shows the reason from the server', async () => {
  answers = [fail(409, 'CHAT_FAILED', 'Please wait for the previous answer.')];
  await open();
  await send('Hi');
  expect(screen.getByText('Please wait for the previous answer.')).toBeTruthy();
});

test('without a connection the typed text goes back to the box', async () => {
  answers = [offline];
  await open();
  await send('Hi');
  expect(screen.getByText('Cannot reach the server. Check your internet connection and try again.')).toBeTruthy();
  expect(input().props.value).toBe('Hi');
  expect(screen.queryByText('Hi')).toBeNull();
  await tap('Send');
  expect(screen.getByText('Default answer')).toBeTruthy();
  expect(screen.queryByText('Cannot reach the server. Check your internet connection and try again.')).toBeNull();
});

test('without a connection, text typed meanwhile is not overwritten', async () => {
  const { waiting, finish } = delayed(offline);
  answers = [waiting];
  await open();
  await send('First');
  await type('Second');
  await finish();
  expect(input().props.value).toBe('Second');
  expect(screen.getByText('First')).toBeTruthy();
  expect(button('Retry')).toBeEnabled();
});

test('without a connection the quick replies come back', async () => {
  answers = [answer('Choose one', CHIPS), offline];
  await open();
  await send('Hi');
  await tap('Timings');
  expect(screen.getByText('Cannot reach the server. Check your internet connection and try again.')).toBeTruthy();
  expect(button('Timings')).toBeTruthy();
});

test('RATE_LIMITED shows the wait', async () => {
  answers = [fail(429, 'RATE_LIMITED', 'Please wait 24 seconds'), fail(429, 'RATE_LIMITED')];
  await open();
  await send('Hi');
  expect(screen.getByText('Please wait 24 seconds, then try again.')).toBeTruthy();
  await tap('Retry');
  expect(screen.getByText('Too many messages. Please wait a few minutes, then try again.')).toBeTruthy();
});

test('the chosen language is stored and sent', async () => {
  await open();
  await tap('Chat language: English');
  await press(screen.getByRole('radio', { name: 'தமிழ்' }));
  await send('Hi', 'ta');
  expect(sent).toEqual([{ patient_id: 1, text: 'Hi', language: 'ta' }]);
  expect(await getChatLanguage()).toBe('ta');
});

test('the stored language is used after a restart', async () => {
  await saveChatLanguage('hi');
  await open();
  await send('Hi', 'hi');
  expect(sent).toEqual([{ patient_id: 1, text: 'Hi', language: 'hi' }]);
});

test('switching patient shows only their history, also when an answer arrives late', async () => {
  const { waiting, finish } = delayed(answer('Late answer for owner', CHIPS));
  answers = [waiting];
  await open();
  await send('Question of owner');
  await type('Unsent draft');
  await switchTo('Child');
  await finish();

  expect(histories).toEqual(['1', '2']);
  expect(screen.getByText('Answer for child')).toBeTruthy();
  for (const text of ['Old answer', 'Question of owner', 'Late answer for owner', 'Timings']) {
    expect(screen.queryByText(text)).toBeNull();
  }
  expect(input().props.value).toBe('');

  await send('Question of child');
  expect(sent[1]).toEqual({ patient_id: 2, text: 'Question of child', language: 'en' });

  await switchTo('Owner');
  expect(histories).toEqual(['1', '2', '1']);
  expect(screen.getByText('Old answer')).toBeTruthy();
  expect(screen.queryByText('Question of child')).toBeNull();
});

const NAME = 'Discharge_Summary_DS-0012.pdf';
const PDF_BUTTON = `Open Discharge summary, ${NAME}`;
const FILE = { type: 'application/pdf', name: NAME, url: '/chat/files/link' };
const PDF_BYTES = new Uint8Array([0x25, 0x50, 0x44, 0x46, 0x2d]).buffer;
const NOT_DOWNLOADED = 'The file could not be downloaded, please try again';
const download =
  (content: ArrayBuffer, status = 200): Answer =>
  async (config) =>
    reply(config, status, content);

/** Opens the chat with the button of a PDF. */
async function openWithPdf(os: typeof Platform.OS, ...downloads: Answer[]) {
  jest.replaceProperty(Platform, 'OS', os);
  answers = [answer('Here', [], { attachments: [FILE] })];
  fileAnswers = downloads;
  await open();
  await send('my file');
}

describe('PDF files', () => {
  afterEach(() => jest.restoreAllMocks());

  test('Android: downloaded with the session, opened by another app, and can be deleted', async () => {
    await openWithPdf('android', async (config) => {
      expect(config.headers.get('Authorization')).toBe('Bearer test');
      return reply(config, 200, PDF_BYTES);
    });
    await tap(PDF_BUTTON);
    expect(mockFiles.written).toEqual([[NAME, 5]]);
    expect(mockView.mock.calls).toEqual([
      ['android.intent.action.VIEW', { data: `content://cache/${NAME}`, flags: 1, type: 'application/pdf' }],
    ]);
    expect(mockShare).not.toHaveBeenCalled();
    deleteChatFiles();
    expect(mockFiles.exists).toBe(false);
  });

  test('iOS: shown in Quick Look', async () => {
    await openWithPdf('ios', download(PDF_BYTES));
    await tap(PDF_BUTTON);
    expect(mockFiles.previewed).toEqual([[NAME, { mimeType: 'application/pdf', title: NAME }]]);
    expect(mockView).not.toHaveBeenCalled();
  });

  test.each([
    ['a failed download', fail(500, 'INTERNAL'), NOT_DOWNLOADED],
    ['a status other than 200', download(PDF_BYTES, 206), NOT_DOWNLOADED],
    ['an empty file', download(new ArrayBuffer(0)), NOT_DOWNLOADED],
    ['content that is not a PDF', download(new Uint8Array([0x3c, 0x68, 0x74, 0x6d, 0x6c]).buffer), NOT_DOWNLOADED],
    ['an expired link', fail(404, 'NOT_FOUND'), 'This file link has expired. Please ask for the file again.'],
    ['no connection', offline, 'Cannot reach the server. Check your internet connection and try again.'],
  ])('%s is explained and nothing is saved or opened', async (_name, failure, message) => {
    await openWithPdf('android', failure, download(PDF_BYTES));
    await tap(PDF_BUTTON);
    expect(screen.getByText(message)).toBeTruthy();
    expect(mockFiles.written).toEqual([]);
    expect(mockView).not.toHaveBeenCalled();
    expect(mockShare).not.toHaveBeenCalled();
    await tap(PDF_BUTTON);
    expect(mockView).toHaveBeenCalledTimes(1);
    expect(screen.queryByText(message)).toBeNull();
  });

  test('without an app for PDFs the share sheet opens, or the app says what to install', async () => {
    mockView.mockRejectedValue(new Error('no activity'));
    await openWithPdf('android', download(PDF_BYTES), download(PDF_BYTES), download(PDF_BYTES));
    const install = 'Install a PDF reader such as Google Drive or Adobe Acrobat Reader to open this file.';
    await tap(PDF_BUTTON);
    expect(mockShare.mock.calls).toEqual([
      [`file:///cache/${NAME}`, { mimeType: 'application/pdf', UTI: 'com.adobe.pdf', dialogTitle: NAME }],
    ]);
    expect(screen.queryByText(install)).toBeNull();
    mockShare.mockRejectedValueOnce(new Error('failed'));
    await tap(PDF_BUTTON);
    expect(screen.getByText(install)).toBeTruthy();
    mockCanShare.mockReturnValue(false);
    await tap(PDF_BUTTON);
    expect(screen.getByText(install)).toBeTruthy();
    expect(mockShare).toHaveBeenCalledTimes(2);
  });

  test('a double tap downloads and opens the file once', async () => {
    const slow = delayed(download(PDF_BYTES));
    await openWithPdf('android', slow.waiting, download(PDF_BYTES));
    const onPress = button(PDF_BUTTON);
    // Both taps come before the button is drawn as disabled.
    await act(async () => {
      void fireEvent.press(onPress);
      void fireEvent.press(onPress);
    });
    await settle();
    expect(button(PDF_BUTTON)).toBeDisabled();
    expect(button(PDF_BUTTON)).toBeBusy();
    expect(fileAnswers).toHaveLength(1);
    await slow.finish();
    expect(mockView).toHaveBeenCalledTimes(1);
    expect(button(PDF_BUTTON)).toBeEnabled();
  });

  test('a file that arrives after signing out is not kept', async () => {
    const slow = delayed(download(PDF_BYTES));
    await openWithPdf('android', slow.waiting);
    await tap(PDF_BUTTON);
    await clearTokens();
    await slow.finish();
    expect(mockFiles.written).toEqual([]);
    expect(mockView).not.toHaveBeenCalled();
  });
});

const FLOW = { flow_id: 5, version: 2 };
const cards = (...list: object[]): Answer => answer('Choose', [], { cards: list });
const APPOINTMENT = { booking_id: 'APT1', doctor_name: 'Dr. Test', date: '2026-12-18', time: '09:00', status: 'CONFIRMED' };
const TABLE = {
  type: 'appointment_table',
  title: 'Upcoming appointments',
  patient_name: 'Child',
  columns: { when: 'Date and time', doctor: 'Doctor', department: 'Department', status: 'Status', booking_id: 'Booking ID' },
  appointments: [
    {
      ...APPOINTMENT,
      department: 'Cardiology',
      status_label: 'Confirmed',
      buttons: [{ type: 'reschedule', title: 'Reschedule' }, { type: 'cancel', title: 'Cancel' }],
    },
    { ...APPOINTMENT, booking_id: 'APT2', department: 'Cardiology', status: 'CANCELLED', status_label: 'Cancelled', buttons: [] },
  ],
};
const action = (type: string, payload: object) => ({ patient_id: 1, language: 'en', action: { type, ...FLOW, payload } });

test.each([
  ['doctor', { type: 'doctor_list', doctors: [{ id: 7, name: 'Dr. Test', next_date: '2026-12-18' }] }, 'Select Dr. Test', action('select_doctor', { doctor_id: 7 })],
  ['date', { type: 'slot_picker', mode: 'book', doctor_id: 7, doctor_name: 'Dr. Test', dates: ['2026-12-18'], slots: [] }, 'Fri 18 Dec', action('select_date', { date: '2026-12-18' })],
  ['time', { type: 'slot_picker', mode: 'book', doctor_id: 7, doctor_name: 'Dr. Test', dates: ['2026-12-18'], selected_date: '2026-12-18', slots: ['09:00'] }, '9:00 am', action('select_slot', { date: '2026-12-18', time: '09:00' })],
  ['appointment', TABLE, 'Reschedule APT1', action('reschedule', { booking_id: 'APT1' })],
  ['appointment button', { type: 'appointment_actions', appointment: APPOINTMENT, buttons: [{ type: 'cancel', title: 'Cancel it' }] }, 'Cancel it', action('cancel', { booking_id: 'APT1' })],
])('a tap on a card sends the chosen %s as an action', async (_name, card, label, expected) => {
  answers = [cards({ ...FLOW, ...card })];
  await open();
  await send('a');
  await tap(label);
  expect(sent[1]).toEqual(expected);
  // The card stays, but only the newest one can be used.
  expect(button(label)).toBeDisabled();
});

const BOOKING = {
  patient_name: 'Child',
  patient_relationship: 'Son',
  doctor_name: 'Dr. Test',
  department: 'Cardiology',
  date: '2026-12-18',
  time: '09:00',
  reason: 'Fever',
  insurance: 'Self-pay',
};

test('the confirm card shows reason and insurance without asking again, then the booking is shown', async () => {
  const buttons = [{ type: 'confirm', title: 'Confirm' }, { type: 'change', title: 'Change' }];
  answers = [
    cards({ ...FLOW, type: 'confirm_booking', mode: 'book', ...BOOKING, buttons }),
    answer('Booked', [{ id: 'btn_my_appts', title: 'My appointments' }], {
      cards: [{ type: 'booking_confirmed', booking_id: 'APT123', ...BOOKING }],
    }),
  ];
  await open();
  await send('a');
  for (const text of ['Child (Son)', 'Cardiology', 'Fri 18 Dec 2026 · 9:00 am', 'Reason', 'Fever', 'Insurance', 'Self-pay']) {
    expect(screen.getByText(text)).toBeTruthy();
  }
  expect(screen.queryByLabelText(/^Reason for/)).toBeNull();
  await tap('Confirm');
  expect(sent[1]).toEqual({ patient_id: 1, language: 'en', action: { type: 'confirm', ...FLOW } });
  expect(screen.getByText('APT123')).toBeTruthy();
  expect(button('My appointments')).toBeEnabled();
  expect(screen).toHavePathname('/chat');
});

test.each([
  ['booking', { type: 'booking_confirmed', booking_id: 'APT123', ...BOOKING }, 1],
  ['cancellation', { type: 'appointment_actions', appointment: { ...APPOINTMENT, status: 'CANCELLED' }, buttons: [] }, 1],
  ['look at an appointment', { type: 'appointment_actions', appointment: APPOINTMENT, buttons: [] }, 0],
])('after a %s in the chat, My Appointments loads again if it changed', async (_name, card, reloads) => {
  let lists = 0;
  api.defaults.adapter = async (config) => {
    if (!config.url?.startsWith('/appointments')) return server(config);
    lists += 1;
    return reply(config, 200, []);
  };
  answers = [cards(card)];
  await renderRouter(routes, { initialUrl: '/appointments' });
  await settle();
  const before = lists;
  await act(async () => router.navigate('/chat'));
  await settle();
  await send('a');
  expect(lists > before).toBe(!!reloads);
});

test('appointments are a grid with a header, coloured statuses and buttons under the upcoming rows', async () => {
  answers = [cards({ ...FLOW, ...TABLE })];
  await open();
  await send('my appointments');
  for (const text of ['Child', 'Date and time', 'Doctor', 'Department', 'Status', 'Booking ID: APT2', 'Build test']) {
    expect(screen.getAllByText(text).length).toBeGreaterThan(0);
  }
  expect(screen.getAllByText('Fri 18 Dec 2026')).toHaveLength(2);
  expect(screen.getByText('Confirmed')).toHaveStyle({ color: '#166534' });
  expect(screen.getByText('Cancelled')).toHaveStyle({ color: '#374151' });
  expect(button('Cancel APT1')).toBeEnabled();
  expect(screen.queryByRole('button', { name: /APT2/ })).toBeNull();
});

const CANNOT_SHOW = /cannot be shown|No appointments to show/;

// The backend's tests check that this list has every type it can send.
test.each(Object.entries(chatCards))('the app can draw a %s card, also from the history', async (type, card) => {
  const known = { file: /Discharge summary/, record_summary: 'Item A', contact: 'Call now', bill_table: '₹1,250.00', balance_summary: '₹850.00', payment_table: '9876', insurance_status: 'Star Health' }[type] ?? /Dr\. Test/;
  historyAnswers = [async (c) => reply(c, 200, [{ id: 1, role: 'assistant', text: 'Old', cards: [{ type, ...card }] }])];
  answers = [cards({ type, ...card })];
  await open();
  const drawn = () => screen.queryAllByText(known).length + screen.queryAllByLabelText(known).length;
  const before = drawn();
  expect(before).toBeGreaterThan(0);
  await send('a');
  expect(drawn()).toBeGreaterThan(before);
  expect(screen.queryByText(CANNOT_SHOW)).toBeNull();
});

test.each([
  ['without rows', { ...TABLE, appointments: [] }, 'No appointments to show'],
  ['of an unknown type', { type: 'from_the_future' }, /cannot be shown/],
])('a card %s has a text instead of nothing', async (_name, card, text) => {
  answers = [cards(card)];
  await open();
  await send('a');
  expect(screen.getByText(text)).toBeTruthy();
  expect(screen.getByText('Choose')).toBeTruthy();
});

test('rescheduling in the chat can have a reason, and the appointment can be kept', async () => {
  const buttons = [{ type: 'confirm', title: 'Confirm' }, { type: 'keep', title: 'Keep appointment' }];
  answers = [
    cards({ ...FLOW, type: 'confirm_booking', mode: 'reschedule', ...BOOKING, old_date: '2026-12-17', old_time: '11:00', old_doctor_name: 'Dr. Before', buttons }),
  ];
  await open();
  await send('a');
  for (const text of ['Old', 'Thu 17 Dec 2026', 'Dr. Before', 'New', 'Fri 18 Dec 2026', 'Dr. Test']) {
    expect(screen.getByText(text)).toBeTruthy();
  }
  expect(button('Keep appointment')).toBeEnabled();
  await fireEvent.changeText(screen.getByLabelText(/^Reason for the change/), ' Travelling ');
  await tap('Confirm');
  expect(sent[1]).toEqual(action('confirm', { reason: 'Travelling' }));
});

test('bills are a grid with coloured statuses, and of the history only the number of rows', async () => {
  const { bill_table: bills, insurance_status: insurance } = chatCards;
  const rows = [
    { ...bills.bills[0], bill_no: 'INV-2', date: undefined, status: 'PAID', status_label: 'Paid' },
    ...bills.bills,
    { ...bills.bills[0], bill_no: 'INV-3', status: 'UNPAID', status_label: 'Unpaid' },
  ];
  historyAnswers = [
    async (c) => reply(c, 200, [{ id: 1, role: 'assistant', text: 'Old', cards: [{ type: 'bill_table', row_count: 7 }] }]),
  ];
  answers = [cards({ type: 'bill_table', ...bills, bills: rows }), cards({ type: 'insurance_status', ...insurance, policies: [] })];
  await open();
  expect(screen.getByText(/^Rows shown here: 7\./)).toBeTruthy();
  await send('my bills');
  for (const text of ['Child', 'My bills', 'Date', 'Description', 'Amount', 'Status', 'Bill no.: INV-1', '-']) {
    expect(screen.getByText(text)).toBeTruthy();
  }
  expect(screen.getByText('Paid')).toHaveStyle({ color: '#166534' });
  expect(screen.getByText('Partly paid')).toHaveStyle({ color: '#92400E' });
  expect(screen.getByText('Unpaid')).toHaveStyle({ color: '#991B1B' });
  expect(screen.queryByRole('button', { name: /pay|invoice/i })).toBeNull();
  await send('insurance');
  expect(screen.getByText('Fri 18 Dec 2026: Self-pay')).toBeTruthy();
  expect(screen.queryByText('Provider')).toBeNull();
});

test('file and record cards are shown', async () => {
  answers = [
    cards(
      { type: 'file', kind: 'discharge', name: NAME, media_type: 'application/pdf', url: '/chat/files/link', date: '2026-10-13' },
      { type: 'record_summary', section: 'diagnoses', title: 'Diagnoses', items: [{ label: 'Item A', value: 'Primary' }] },
    ),
  ];
  fileAnswers = [download(PDF_BYTES)];
  await open();
  await send('a');
  expect(screen.getByText('Item A')).toBeTruthy();
  expect(screen.getByText('Discharge summary, 13 Oct 2026')).toBeTruthy();
  expect(screen.getByText(NAME)).toBeTruthy();
  await tap(`Open Discharge summary, 13 Oct 2026, ${NAME}`);
  expect(mockFiles.written).toEqual([[NAME, 5]]);
});

test('an X-ray is shown inside the app and deleted when it is closed', async () => {
  const card = { type: 'file', kind: 'xray', name: 'XRay_0007.png', media_type: 'image/png', url: '/chat/files/link' };
  answers = [cards({ ...card, date: '2026-12-02', note: 'Clear lungs' })];
  fileAnswers = [async (config) => reply(config, 200, new ArrayBuffer(3))];
  await open();
  await send('my x-ray');
  expect(screen.getByText('Wed 2 Dec 2026')).toBeTruthy();
  expect(screen.getByText('Clear lungs')).toBeTruthy();
  await tap('Open XRay_0007.png');
  const image = () => screen.getByLabelText('XRay_0007.png');
  expect(image().props.source).toEqual({ uri: 'file:///cache/XRay_0007.png' });
  expect(mockFiles.previewed).toEqual([]);
  const width = () => (image().props.style as { width: number }).width;
  const before = width();
  expect(button('Smaller')).toBeDisabled();
  await tap('Larger');
  expect(width()).toBe(before * 2);
  await tap('Close');
  expect(screen.queryByLabelText('XRay_0007.png')).toBeNull();
  expect(mockFiles.exists).toBe(false);
});

test('without a connection a tap can be repeated on the card, and the typed text stays', async () => {
  answers = [cards({ ...FLOW, type: 'doctor_list', doctors: [{ id: 7, name: 'Dr. Test' }] }), offline];
  await open();
  await send('a');
  await type('My draft');
  await tap('Select Dr. Test');
  expect(button('Select Dr. Test')).toBeEnabled();
  expect(input().props.value).toBe('My draft');
  await tap('Select Dr. Test');
  expect(sent[2]).toEqual(sent[1]);
});

test('a chat without messages welcomes the patient, and a starter asks at once', async () => {
  historyAnswers = [async (c) => reply(c, 200, [])];
  await open();
  expect(screen.getByText('Patient Desk Assistant')).toBeTruthy();
  expect(screen.getByText('online')).toBeTruthy();
  expect(screen.getByText(/^Hello!/)).toBeTruthy();
  for (const name of ['Book an appointment', 'My Appointments', 'My bills', 'My records', 'Talk to staff']) {
    expect(button(name)).toBeEnabled();
  }
  await type('My draft');
  await tap('I have a fever');
  expect(sent).toEqual([{ patient_id: 1, text: 'I have a fever', language: 'en' }]);
  expect(input().props.value).toBe('My draft');
  expect(screen.queryByText(/^Hello!/)).toBeNull();
});

test('a starter of a section uses the quick reply of the server, for the chosen patient', async () => {
  historyAnswers = [async (c) => reply(c, 200, [])];
  await open();
  await tap('My bills');
  expect(sent).toEqual([{ patient_id: 1, quick_reply_id: 'bl_bills_1', language: 'en' }]);
});

test('the header says when the server cannot be reached', async () => {
  answers = [offline];
  await open();
  await send('Hi');
  expect(screen.getByText('No connection')).toBeTruthy();
  await tap('Send');
  expect(screen.getByText('online')).toBeTruthy();
});

test('messages of one sender have one time, and every day its date', async () => {
  const at = (days: number, minute: number) => {
    const day = new Date();
    const time = new Date(day.getFullYear(), day.getMonth(), day.getDate() - days, 9, minute);
    return new Date(time.getTime() - time.getTimezoneOffset() * 60_000).toISOString().slice(0, 19);
  };
  const message = (id: number, role: string, created_at: string) => ({ id, role, text: `Text ${id}`, created_at });
  historyAnswers = [
    async (c) =>
      reply(c, 200, [
        message(1, 'user', at(1, 1)),
        message(2, 'user', at(1, 2)),
        message(3, 'assistant', at(1, 3)),
        message(4, 'user', at(0, 4)),
      ]),
  ];
  await open();
  expect(screen.getAllByText('Yesterday')).toHaveLength(1);
  expect(screen.getAllByText('Today')).toHaveLength(1);
  expect(screen.queryByText('9:01 am')).toBeNull();
  for (const time of ['9:02 am', '9:03 am', '9:04 am']) expect(screen.getByText(time)).toBeTruthy();
  expect(screen.getAllByLabelText('Sent')).toHaveLength(2);
});

test('answers are plain text without marks or data, and what the patient typed stays', async () => {
  answers = [answer('## Hours\n**Open** from *9*\n- Monday'), answer('{"intent": "X"}')];
  await open();
  await send('**Hi**');
  expect(screen.getByText('**Hi**')).toBeTruthy();
  expect(screen.getByText('Hours\nOpen from 9\n• Monday')).toBeTruthy();
  await send('again');
  expect(screen.queryByText(/intent/)).toBeNull();
});

test('every message can be selected to copy it', async () => {
  await open();
  for (const text of ['Old question', 'Old answer']) expect(screen.getByText(text).props.selectable).toBe(true);
});

test('scrolled up, a button leads to the newest message', async () => {
  await open();
  const scrollTo = (y: number) =>
    fireEvent.scroll(screen.getByTestId('chat-scroll'), {
      nativeEvent: { contentOffset: { x: 0, y }, contentSize: { width: 360, height: 2000 }, layoutMeasurement: { width: 360, height: 500 } },
    });
  expect(screen.queryByRole('button', { name: 'Go to the latest message' })).toBeNull();
  await scrollTo(300);
  expect(button('Go to the latest message')).toBeEnabled();
  await scrollTo(1500);
  expect(screen.queryByRole('button', { name: 'Go to the latest message' })).toBeNull();
});
