import { act, fireEvent, screen } from '@testing-library/react-native';
import { AxiosError, type AxiosAdapter, type AxiosResponse } from 'axios';
import { router } from 'expo-router';
import { renderRouter } from 'expo-router/testing-library';
import { Alert } from 'react-native';

import { api, publicApi } from '../api/client';
import { clearSelectedPatientId, getSelectedPatientId } from '../storage/selectedPatient';
import { saveTokens } from '../storage/tokens';
import { routes } from '../testUtils/routes';

jest.mock('../config', () => ({ API_BASE_URL: 'https://api.test' }));
jest.mock('@expo/vector-icons/Ionicons', () => 'Icon');
jest.mock('expo-crypto', () => {
  let count = 0;
  return { randomUUID: () => `uuid-${++count}` };
});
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

const fail = (status: number, error_code: string) => async (config: Request) =>
  reply(config, status, { error_code, message: 'server text' });
const offline = async (config: Request): Promise<AxiosResponse> => {
  throw new AxiosError('failed', AxiosError.ERR_NETWORK, config);
};

const DOCTOR = { id: 7, name: 'Dr. Test', department: 'Cardiology', department_id: 3 };
const PATIENTS = [
  { id: 2, name: 'Child', relationship: 'SON', is_self: false },
  { id: 1, name: 'Owner', relationship: 'SELF', is_self: true },
];
const DATA: Record<string, unknown> = {
  '/hospital/config': { name: 'Hospital', primary_color: '#000000', languages: [] },
  '/patients': { primary_patient_id: 1, patients: PATIENTS },
  '/departments': [{ id: 3, name: 'Cardiology' }],
  '/doctors?department_id=3': [DOCTOR],
  '/doctors/7': DOCTOR,
  '/doctors/7/available-dates?days=14': ['2026-12-18'],
};

const getSlots = jest.fn<Promise<AxiosResponse>, [Request]>();
const book = jest.fn<Promise<AxiosResponse>, [Request]>();
const bodies = () => book.mock.calls.map(([config]) => JSON.parse(config.data));

// renderRouter switches Jest to fake timers.
const settle = () => act(async () => void (await jest.advanceTimersByTimeAsync(1000)));
async function tap(name: string) {
  await fireEvent.press(screen.getByRole('button', { name }));
  await settle();
}
async function open(initialUrl: string) {
  await renderRouter(routes, { initialUrl });
  await settle();
}
/** From the first booking screen to the confirm screen, as a user does it. */
async function chooseSlot(time = '9:30 am') {
  await tap('Cardiology');
  await tap('Dr. Test');
  await tap('Fri 18 Dec');
  await tap(time);
}

beforeEach(async () => {
  getSlots.mockReset().mockImplementation(async (config) => reply(config, 200, ['09:30', '10:00']));
  book.mockReset().mockImplementation(async (config) => {
    const { date, time } = JSON.parse(config.data);
    return reply(config, 201, { booking_id: 'APT12345', patient_name: 'P', doctor_name: 'Dr. Test', date, time });
  });
  api.defaults.adapter = async (config) => {
    const url = config.url ?? '';
    if (config.method === 'post' && url === '/appointments') return book(config);
    if (url === '/doctors/7/slots?date=2026-12-18') return getSlots(config);
    return url in DATA ? reply(config, 200, DATA[url]) : reply(config, 404, { error_code: 'NOT_FOUND', message: url });
  };
  await clearSelectedPatientId();
  await saveTokens({ access_token: 'a', refresh_token: 'r' });
});

test('books once on a double tap and shows the booking', async () => {
  let finish = () => {};
  book.mockImplementationOnce(
    (config) =>
      new Promise((resolve) => {
        const data = { booking_id: 'APT12345', patient_name: 'P', date: '2026-12-18', time: '09:30' };
        finish = () => resolve(reply(config, 201, data));
      }),
  );
  await open('/book');
  await chooseSlot();
  await fireEvent.changeText(screen.getByLabelText('Reason for the visit'), ' Check-up ');

  await tap('Confirm booking');
  expect(screen.getByRole('button', { name: 'Confirm booking' })).toBeDisabled();
  await tap('Confirm booking');
  await act(async () => finish());
  await settle();

  expect(bodies()).toEqual([
    {
      patient_id: 1,
      doctor_id: 7,
      date: '2026-12-18',
      time: '09:30',
      reason: 'Check-up',
      idempotency_key: expect.stringMatching(/^uuid-/),
    },
  ]);
  expect(screen.getByText('APT12345')).toBeTruthy();
  expect(screen.getByText('Fri 18 Dec, 9:30 am')).toBeTruthy();

  await fireEvent.press(screen.getAllByRole('button', { name: 'My Appointments' })[0]); // the last one is the tab
  await settle();
  expect(screen).toHavePathname('/appointments');
});

test('a retry after a network failure repeats the same key and details; a new booking gets a new key', async () => {
  book.mockImplementationOnce(offline);
  await open('/book');
  await chooseSlot();
  await tap('Confirm booking');

  expect(screen.getByText('Cannot reach the server. Check your internet connection and try again.')).toBeTruthy();
  expect(screen.getByText(/will not book twice/)).toBeTruthy();
  expect(screen.getByLabelText('Reason for the visit').props.editable).toBe(false);

  // Choosing another patient now must not change the request that may already be booked.
  await tap('Change patient');
  await fireEvent.press(screen.getByRole('radio', { name: 'Child' }));
  await settle();
  await tap('Confirm booking');
  expect(screen.getByText('APT12345')).toBeTruthy();
  const [first, second] = bodies();
  expect(second).toEqual(first);

  await tap('Book another');
  await chooseSlot('10:00 am');
  await tap('Confirm booking');
  expect(bodies()[2].idempotency_key).not.toBe(first.idempotency_key);
  expect(bodies()[2].patient_id).toBe(2);
});

test('SLOT_TAKEN goes back to the times and loads them again', async () => {
  book.mockImplementationOnce(fail(409, 'SLOT_TAKEN'));
  await open('/book');
  await chooseSlot();
  expect(getSlots).toHaveBeenCalledTimes(1);
  getSlots.mockImplementation(async (config) => reply(config, 200, ['10:00']));

  await tap('Confirm booking');

  expect(screen.getByText('That time was just taken. Please choose another.')).toBeTruthy();
  expect(getSlots).toHaveBeenCalledTimes(2);
  expect(screen.queryByRole('button', { name: '9:30 am' })).toBeNull();

  await tap('10:00 am');
  // Coming back to the times: the old message no longer applies.
  await act(async () => router.back());
  await settle();
  expect(screen.queryByText(/just taken/)).toBeNull();

  await tap('10:00 am');
  await tap('Confirm booking');
  expect(screen.getByText('APT12345')).toBeTruthy();
});

test('FORBIDDEN_PATIENT stays on the form and can be tried again', async () => {
  book.mockImplementationOnce(fail(403, 'FORBIDDEN_PATIENT'));
  await open('/book');
  await chooseSlot();
  await tap('Confirm booking');

  expect(screen.getByText(/do not have access to this patient/)).toBeTruthy();
  expect(screen.queryByText(/will not book twice/)).toBeNull();
  expect(screen.getByRole('button', { name: 'Confirm booking' })).toBeEnabled();
});

test('an expired access token is refreshed and the same booking is sent again', async () => {
  book.mockImplementationOnce(fail(401, 'UNAUTHORIZED'));
  publicApi.defaults.adapter = async (config) =>
    reply(config, 200, { access_token: 'new', refresh_token: 'new-r', expires_in: 1800 });
  await open('/book');
  await chooseSlot();
  await tap('Confirm booking');

  expect(screen.getByText('APT12345')).toBeTruthy();
  const [first, second] = bodies();
  expect(second).toEqual(first);
});

test('without patients the confirm screen says why and can load them', async () => {
  const online = api.defaults.adapter as AxiosAdapter;
  api.defaults.adapter = (config) => (config.url === '/patients' ? offline(config) : online(config));
  await open('/book');
  await chooseSlot();
  expect(screen.getByText('Cannot reach the server. Check your internet connection and try again.')).toBeTruthy();
  expect(screen.queryByRole('button', { name: 'Confirm booking' })).toBeNull();

  api.defaults.adapter = online;
  await tap('Load patients');
  await tap('Confirm booking');
  expect(bodies()[0].patient_id).toBe(1);
});

test.each([
  ['an unknown outcome', offline, 'Booking not confirmed'],
  ['a refusal', fail(403, 'FORBIDDEN_PATIENT'), 'Not booked'],
])('%s is still reported when the user went back meanwhile', async (_name, answer, title) => {
  const alert = jest.spyOn(Alert, 'alert').mockImplementation(() => {});
  alert.mockClear();
  let finish = () => {};
  book.mockImplementationOnce(
    (config) => new Promise((resolve, reject) => (finish = () => void answer(config).then(resolve, reject))),
  );
  await open('/book');
  await chooseSlot();
  await tap('Confirm booking');
  await act(async () => router.back());
  await settle();
  await act(async () => finish());
  await settle();

  expect(alert).toHaveBeenCalledTimes(1);
  expect(alert).toHaveBeenCalledWith(title, expect.any(String));
});

test('a date without free times shows the empty state', async () => {
  getSlots.mockImplementation(async (config) => reply(config, 200, []));
  await open('/book/doctor/7');
  await tap('Fri 18 Dec');
  expect(screen.getByText(/No slots on this date/)).toBeTruthy();
});

test('the patient switcher lists the own patient first and remembers the choice', async () => {
  await open('/');
  await tap('Change patient');
  expect(screen.getAllByRole('radio').map((option) => option.props.accessibilityLabel)).toEqual(['Owner', 'Child']);
  expect(screen.getByRole('radio', { name: 'Owner' })).toBeChecked();

  await fireEvent.press(screen.getByRole('radio', { name: 'Child' }));
  await settle();
  expect(await getSelectedPatientId()).toBe(2);

  // The app is opened again: the booking is for the remembered patient.
  await screen.unmount();
  await open('/book');
  await chooseSlot();
  await tap('Confirm booking');
  expect(bodies()[0].patient_id).toBe(2);
});
