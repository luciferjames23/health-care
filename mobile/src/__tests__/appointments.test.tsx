import { act, fireEvent, screen } from '@testing-library/react-native';
import { AxiosError, type AxiosAdapter, type AxiosResponse } from 'axios';
import { router } from 'expo-router';
import { renderRouter } from 'expo-router/testing-library';

import { api } from '../api/client';
import type { Appointment } from '../api/types';
import { clearSelectedPatientId } from '../storage/selectedPatient';
import { saveTokens } from '../storage/tokens';
import { routes } from '../testUtils/routes';

jest.mock('../config', () => ({ API_BASE_URL: 'https://api.test' }));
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
type Answer = (config: Request) => Promise<AxiosResponse>;

function reply(config: Request, status: number, data: unknown): AxiosResponse {
  const response = { config, status, data, statusText: '', headers: {} } as AxiosResponse;
  if (status >= 400) throw new AxiosError('failed', undefined, config, null, response);
  return response;
}
const fail =
  (status: number, error_code: string): Answer =>
  async (config) =>
    reply(config, status, { error_code, message: 'server text' });
const offline: Answer = async (config) => {
  throw new AxiosError('failed', AxiosError.ERR_NETWORK, config);
};

const DOCTOR = { id: 7, name: 'Dr. Test', department: 'Cardiology', department_id: 3 };
const PATIENTS = [
  { id: 1, name: 'Owner', relationship: 'SELF', is_self: true },
  { id: 2, name: 'Child', relationship: 'SON', is_self: false },
];

/** A small server: the lists follow from the appointments, as in the backend. */
let appointments: Appointment[];
let slots: string[];
/** Answers for the next requests, by "METHOD url". Used once. */
let once: Map<string, Answer>;
let requests: { key: string; body: unknown }[];

function appointment(booking_id: string, status: string, changes: Partial<Appointment> = {}): Appointment {
  const isOpen = status === 'CONFIRMED';
  return {
    booking_id,
    patient_id: 1,
    patient_name: 'Owner',
    doctor_id: 7,
    doctor_name: 'Dr. Test',
    department: 'Cardiology',
    date: '2026-12-17',
    time: '09:00',
    status,
    can_cancel: isOpen,
    can_reschedule: isOpen,
    ...changes,
  };
}

const server: Answer = async (config) => {
  const url = config.url ?? '';
  const key = `${config.method?.toUpperCase()} ${url}`;
  const body = config.data ? JSON.parse(config.data) : undefined;
  requests.push({ key, body });
  const special = once.get(key);
  if (special) {
    once.delete(key);
    return special(config);
  }

  const listed = /^GET \/appointments\?patient_id=(\d+)&scope=(upcoming|past)$/.exec(key);
  if (listed) {
    const upcoming = listed[2] === 'upcoming';
    return reply(
      config,
      200,
      appointments.filter((item) => item.patient_id === Number(listed[1]) && item.can_cancel === upcoming),
    );
  }
  const one = /^\w+ \/appointments\/([^/]+)(\/\w+)?$/.exec(key);
  if (one) {
    const index = appointments.findIndex((item) => item.booking_id === one[1]);
    if (one[2] === '/cancel') appointments[index] = appointment(one[1], 'CANCELLED');
    if (one[2] === '/reschedule') appointments[index] = { ...appointments[index], date: body.date, time: body.time };
    return reply(config, 200, appointments[index]);
  }
  if (key === 'POST /appointments') {
    const { patient_id, date, time } = body;
    const booked = appointment('APTNEW', 'CONFIRMED', { patient_id, date, time });
    appointments.push(booked);
    return reply(config, 201, booked);
  }
  const data: Record<string, unknown> = {
    'GET /hospital/config': { name: 'Hospital', primary_color: '#000000', languages: [] },
    'GET /patients': { primary_patient_id: 1, patients: PATIENTS },
    'GET /doctors/7': DOCTOR,
    'GET /doctors/7/available-dates?days=14': ['2026-12-18'],
    'GET /doctors/7/slots?date=2026-12-18': slots,
  };
  return key in data ? reply(config, 200, data[key]) : reply(config, 404, { error_code: 'NOT_FOUND', message: key });
};

const UPCOMING = 'GET /appointments?patient_id=1&scope=upcoming';
const CANCEL = 'POST /appointments/APT1/cancel';
const RESCHEDULE = 'POST /appointments/APT1/reschedule';
const SLOTS = 'GET /doctors/7/slots?date=2026-12-18';
const count = (key: string) => requests.filter((request) => request.key === key).length;
const bodies = (key: string) => requests.filter((request) => request.key === key).map(({ body }) => body);

// renderRouter switches Jest to fake timers.
const settle = () => act(async () => void (await jest.advanceTimersByTimeAsync(1000)));
async function press(element: Parameters<typeof fireEvent.press>[0]) {
  await fireEvent.press(element);
  await settle();
}
const tap = (name: string) => press(screen.getByRole('button', { name }));
const segment = (name: string) => press(screen.getByRole('tab', { name }));
async function open(initialUrl = '/appointments') {
  await renderRouter(routes, { initialUrl });
  await settle();
}
async function openReschedule() {
  await open();
  await press(screen.getByTestId('appointment-APT1'));
  await tap('Reschedule');
  await tap('Fri 18 Dec');
  await tap('10:00 am');
}

beforeEach(async () => {
  appointments = [
    appointment('APT1', 'CONFIRMED'),
    appointment('APT2', 'COMPLETED', { date: '2025-12-19' }),
    appointment('APT3', 'CONFIRMED', { patient_id: 2, doctor_name: 'Dr. Other' }),
  ];
  slots = ['09:30', '10:00'];
  once = new Map();
  requests = [];
  api.defaults.adapter = server;
  await clearSelectedPatientId();
  await saveTokens({ access_token: 'a', refresh_token: 'r' });
});

test('lists both scopes, for the patient chosen in the header', async () => {
  let finish = () => {};
  once.set(UPCOMING, (config) => new Promise((resolve) => (finish = () => resolve(server(config)))));
  await open();
  expect(screen.getByLabelText('Loading')).toBeTruthy();
  await act(async () => finish());
  await settle();
  expect(screen.getByText('Dr. Test')).toBeTruthy();
  expect(screen.getByText('Cardiology')).toBeTruthy();
  expect(screen.getByText('Thu 17 Dec, 9:00 am')).toBeTruthy();
  expect(screen.getByText('Confirmed')).toBeTruthy();

  await segment('Past');
  expect(screen.getByText('Fri 19 Dec 2025, 9:00 am')).toBeTruthy();
  expect(screen.getByText('Completed')).toBeTruthy();
  expect(screen.queryByTestId('appointment-APT1')).toBeNull();

  await tap('Change patient');
  await press(screen.getByRole('radio', { name: 'Child' }));
  expect(screen.getByText('No past appointments.')).toBeTruthy();
  await segment('Upcoming');
  expect(screen.getByText('Dr. Other')).toBeTruthy();
});

test('shows a load error with a retry; a failed pull-to-refresh keeps the list', async () => {
  once.set(UPCOMING, offline);
  await open();
  expect(screen.getByText('Cannot reach the server. Check your internet connection and try again.')).toBeTruthy();
  await tap('Try again');
  expect(screen.getByTestId('appointment-APT1')).toBeTruthy();

  const pull = async () => {
    const { refreshControl } = screen.getByTestId('appointments-scroll').props;
    await act(async () => void refreshControl.props.onRefresh());
    await settle();
  };
  once.set(UPCOMING, offline);
  await pull();
  expect(screen.getByText('Cannot reach the server. Check your internet connection and try again.')).toBeTruthy();
  expect(screen.getByTestId('appointment-APT1')).toBeTruthy();
  await pull();
  expect(screen.queryByText('Cannot reach the server. Check your internet connection and try again.')).toBeNull();
});

test('the buttons follow can_cancel and can_reschedule', async () => {
  appointments[0] = { ...appointments[0], can_reschedule: false };
  await open('/appointments/APT1');
  expect(screen.getByRole('button', { name: 'Cancel appointment' })).toBeEnabled();
  expect(screen.queryByRole('button', { name: 'Reschedule' })).toBeNull();

  appointments[0] = { ...appointments[0], can_cancel: false, can_reschedule: true };
  await screen.unmount();
  await open('/appointments/APT1');
  expect(screen.getByRole('button', { name: 'Reschedule' })).toBeEnabled();
  expect(screen.queryByRole('button', { name: 'Cancel appointment' })).toBeNull();
});

test('cancels once on a double tap, with the reason, and the list is refreshed', async () => {
  await open();
  await press(screen.getByTestId('appointment-APT1'));
  await tap('Cancel appointment');
  expect(count(CANCEL)).toBe(0);
  await fireEvent.changeText(screen.getByLabelText('Reason for cancelling'), ' Travelling ');

  let finish = () => {};
  once.set(CANCEL, (config) => new Promise((resolve) => (finish = () => resolve(server(config)))));
  await tap('Yes, cancel it');
  expect(screen.getByRole('button', { name: 'Yes, cancel it' })).toBeDisabled();
  await tap('Yes, cancel it');
  expect(count(CANCEL)).toBe(1);
  await act(async () => finish());
  await settle();

  expect(bodies(CANCEL)[0]).toEqual({ reason: 'Travelling' });
  expect(screen.getByText('Your appointment is cancelled.')).toBeTruthy();
  expect(screen.getByText('Cancelled')).toBeTruthy();
  expect(screen.queryByRole('button', { name: 'Cancel appointment' })).toBeNull();

  await act(async () => router.back());
  await settle();
  expect(screen.getByText('No upcoming appointments.')).toBeTruthy();
  await segment('Past');
  expect(screen.getByTestId('appointment-APT1')).toBeTruthy();
});

test('without a reason, and after a network failure, cancelling can be tried again', async () => {
  await open('/appointments/APT1');
  await tap('Cancel appointment');
  once.set(CANCEL, offline);
  await tap('Yes, cancel it');
  expect(screen.getByText('Cannot reach the server. Check your internet connection and try again.')).toBeTruthy();

  await tap('Yes, cancel it');
  expect(screen.getByText('Your appointment is cancelled.')).toBeTruthy();
  // The server refuses an empty reason.
  expect(bodies(CANCEL)[1]).toEqual({ reason: expect.stringMatching(/\w/) });
});

test('ALREADY_CANCELLED shows the new status', async () => {
  await open();
  await press(screen.getByTestId('appointment-APT1'));
  appointments[0] = appointment('APT1', 'CANCELLED'); // meanwhile, by the hospital
  once.set(CANCEL, fail(409, 'ALREADY_CANCELLED'));
  await tap('Cancel appointment');
  await tap('Yes, cancel it');

  expect(screen.getByText('This appointment was already cancelled.')).toBeTruthy();
  expect(screen.getByText('Cancelled')).toBeTruthy();
  expect(screen.queryByRole('button', { name: 'Reschedule' })).toBeNull();

  await act(async () => router.back());
  await settle();
  expect(screen.getByText('No upcoming appointments.')).toBeTruthy();
});

test('reschedules with the same doctor and shows the new time', async () => {
  await openReschedule();
  await tap('Confirm new time');

  expect(bodies(RESCHEDULE)).toEqual([{ date: '2026-12-18', time: '10:00', reason: expect.stringMatching(/\w/) }]);
  expect(screen).toHavePathname('/appointments/APT1');
  expect(screen.getByText('Your appointment is rescheduled.')).toBeTruthy();
  expect(screen.getByText('Fri 18 Dec 2026')).toBeTruthy();
  expect(screen.getByText('10:00 am')).toBeTruthy();

  await act(async () => router.back());
  await settle();
  expect(screen).toHavePathname('/appointments');
  expect(screen.getByText('Fri 18 Dec, 10:00 am')).toBeTruthy();
});

test.each([
  ['SLOT_TAKEN', 409, 'That time was just taken. Please choose another.'],
  ['SLOT_IN_PAST', 400, 'That time has already passed. Please choose another.'],
])('%s loads the times again and another one can be chosen', async (code, status, message) => {
  await openReschedule();
  expect(count(SLOTS)).toBe(1);
  slots = ['09:30'];
  once.set(RESCHEDULE, fail(status, code));
  await tap('Confirm new time');

  expect(screen.getByText(message)).toBeTruthy();
  expect(count(SLOTS)).toBe(2);
  expect(screen.queryByRole('button', { name: '10:00 am' })).toBeNull();
  expect(screen.queryByRole('button', { name: 'Confirm new time' })).toBeNull();

  await tap('9:30 am');
  expect(screen.queryByText(message)).toBeNull();
  await tap('Confirm new time');
  expect(screen.getByText('Your appointment is rescheduled.')).toBeTruthy();
});

test('CANNOT_RESCHEDULE goes back to the appointment and shows its new status', async () => {
  await openReschedule();
  appointments[0] = appointment('APT1', 'COMPLETED');
  once.set(RESCHEDULE, fail(409, 'CANNOT_RESCHEDULE'));
  await tap('Confirm new time');

  expect(screen).toHavePathname('/appointments/APT1');
  expect(screen.getByText('This appointment can no longer be rescheduled.')).toBeTruthy();
  expect(screen.getByText('Completed')).toBeTruthy();
  expect(screen.queryByRole('button', { name: 'Reschedule' })).toBeNull();
});

test('after a booking the button opens Upcoming with the new appointment, for its patient', async () => {
  // Past and a detail screen were left open in the tab.
  await open();
  await segment('Past');
  await press(screen.getByTestId('appointment-APT2'));

  await act(async () => router.navigate('/book/doctor/7'));
  await settle();
  await tap('Fri 18 Dec');
  await tap('10:00 am');
  await tap('Confirm booking');
  // Another patient is chosen before the button is pressed.
  await tap('Change patient');
  await press(screen.getByRole('radio', { name: 'Child' }));
  await press(screen.getAllByRole('button', { name: 'My Appointments' })[0]); // the last one is the tab

  expect(screen).toHavePathname('/appointments');
  expect(screen.getByRole('tab', { name: 'Upcoming' })).toBeSelected();
  expect(screen.getByTestId('appointment-APTNEW')).toBeTruthy();
  // The screens that were open before are gone: no second list, no detail screen below it.
  expect(screen.getAllByTestId('appointments-scroll', { includeHiddenElements: true })).toHaveLength(1);
  expect(screen.queryByText('Completed', { includeHiddenElements: true })).toBeNull();
});

test('without upcoming appointments one can be booked from there, but not from Past', async () => {
  appointments = [];
  await open();
  await segment('Past');
  expect(screen.queryByRole('button', { name: 'Book an appointment' })).toBeNull();
  await segment('Upcoming');
  await tap('Book an appointment');
  expect(screen).toHavePathname('/book');
});
