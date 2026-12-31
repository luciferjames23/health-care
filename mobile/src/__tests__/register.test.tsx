import { act, fireEvent, screen } from '@testing-library/react-native';
import { AxiosError, type AxiosAdapter, type AxiosResponse } from 'axios';
import { renderRouter } from 'expo-router/testing-library';

import { api, publicApi } from '../api/client';
import { translate, type TextKey } from '../i18n/strings';
import { checkRegistration } from '../patients/family';
import * as language from '../storage/chatLanguage';
import { clearTokens, getTokens } from '../storage/tokens';
import { routes } from '../testUtils/routes';

jest.mock('../config', () => ({ API_BASE_URL: 'https://api.test' }));
jest.mock('@expo/vector-icons/Ionicons', () => 'Icon');
jest.mock('@react-native-community/datetimepicker', () => 'DateTimePicker');
jest.mock('expo-crypto', () => ({ randomUUID: () => 'test-uuid' }));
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

const PATIENT = { id: 5, patient_code: 'MER-PAT-0000005', name: 'Asha Rao', relationship: 'SELF', is_self: true };
const SIGNED_IN = { access_token: 'a', refresh_token: 'r', expires_in: 1800, patients: [PATIENT], patient: PATIENT };

const register = jest.fn<Promise<AxiosResponse>, [Request]>();
// renderRouter switches Jest to fake timers.
const settle = () => act(async () => void (await jest.advanceTimersByTimeAsync(700)));
const press = async (name: string) => {
  await fireEvent.press(screen.getByRole('button', { name }));
  await settle();
};

beforeEach(async () => {
  await clearTokens();
  await language.clearLanguage();
  await language.forgetLastLanguage();
  register.mockReset().mockImplementation(async (config) => reply(config, 200, SIGNED_IN));
  publicApi.defaults.adapter = async (config) => {
    if (config.url === '/auth/register') return register(config);
    if (config.url === '/auth/otp/request') return reply(config, 202, { expires_in: 300, resend_after: 30 });
    return reply(config, 200, { is_new_user: true, registration_token: 'reg-token', expires_in: 600 });
  };
  api.defaults.adapter = async (config) =>
    config.url === '/account'
      ? reply(config, 200, { phone_last4: '3210', language: 'en', can_edit_self: true })
      : reply(config, 200, config.url === '/patients' ? { patients: [PATIENT] } : { name: 'Hospital', primary_color: '#000000', languages: [] });
});

afterEach(() => jest.restoreAllMocks());

async function openForm() {
  await renderRouter(routes, { initialUrl: '/' });
  await settle();
  await fireEvent.changeText(screen.getByLabelText('Mobile number'), '9876543210');
  await fireEvent.press(screen.getByText('Send code'));
  await settle();
  await fireEvent.changeText(screen.getByLabelText('6-digit code'), '123456');
  await fireEvent.press(screen.getByText('Verify'));
  await settle();
}

async function fillIn() {
  await fireEvent.changeText(screen.getByLabelText('First name'), ' Asha ');
  await fireEvent.changeText(screen.getByLabelText('Last name'), 'Rao');
  await fireEvent.press(screen.getByRole('button', { name: 'Date of birth' }));
  await fireEvent(screen.getByTestId('date-picker'), 'valueChange', {}, new Date(1991, 3, 23));
  await fireEvent.press(screen.getByLabelText('Gender: Female'));
}

test('a new number registers and lands on Home with a one-time message', async () => {
  await openForm();
  expect(screen.getByText(/the hospital will create a record/)).toBeTruthy();
  expect(await getTokens()).toBeNull();
  await fillIn();
  await press('Register');

  const sent = register.mock.calls[0][0];
  expect(sent.headers.get('Authorization')).toBe('Bearer reg-token');
  expect(JSON.parse(sent.data)).toEqual({ first_name: 'Asha', last_name: 'Rao', date_of_birth: '1991-04-23', gender: 'Female' });
  expect(screen.getByText('Asha Rao - Self')).toBeTruthy();
  expect(await getTokens()).toEqual({ access_token: 'a', refresh_token: 'r' });

  const message = 'You are registered. Your Patient ID is MER-PAT-0000005.';
  expect(screen.getByText(message)).toBeTruthy();
  await press('Close');
  expect(screen.queryByText(message)).toBeNull();
});

test('missing details are named and nothing is sent', async () => {
  await openForm();
  await press('Register');
  for (const text of ['Enter the first name', 'Choose the date of birth', 'Choose the gender']) {
    expect(screen.getByText(text)).toBeTruthy();
  }
  expect(register).not.toHaveBeenCalled();
});

test.each([
  [401, 'UNAUTHORIZED', /time to register has ended/],
  [429, 'RATE_LIMITED', /Too many registrations/],
  [422, 'VALIDATION_ERROR', /Some details are not valid/],
  [404, 'NOT_REGISTERED', /isn't registered/],
  [500, 'INTERNAL_ERROR', /Could not register/],
])('%s %s is explained and the form stays', async (status, error_code, text) => {
  register.mockImplementation(async (config) => reply(config, status, { error_code, message: 'x' }));
  await openForm();
  await fillIn();
  await press('Register');
  expect(screen.getByText(text)).toBeTruthy();
  expect(screen.getByLabelText('First name')).toHaveDisplayValue(' Asha ');
});

describe('a number with only inactive patients', () => {
  const message = "Your record needs the hospital's help. Please contact the front desk.";
  const inactive = { error_code: 'RECORD_INACTIVE', message: 'x' };
  const serve = (support_phone: string | null, refusedUrl: string) => {
    const others = publicApi.defaults.adapter as AxiosAdapter;
    publicApi.defaults.adapter = async (config) => {
      if (config.url === refusedUrl) return reply(config, 403, inactive);
      if (config.url === '/hospital/config') {
        return reply(config, 200, { name: 'Hospital', primary_color: '#000000', languages: [], support_phone });
      }
      return others(config);
    };
  };

  test('is told to contact the front desk, with its number, instead of the form', async () => {
    serve('+91 44 5550 0100', '/auth/otp/verify');
    await openForm();
    expect(screen.getByText(message)).toBeTruthy();
    expect(screen.getByRole('button', { name: 'Call front desk, +91 44 5550 0100' })).toBeTruthy();
    expect(screen.queryByLabelText('First name')).toBeNull();
  });

  test('sees the message also when the hospital has no number', async () => {
    serve(null, '/auth/otp/verify');
    await openForm();
    expect(screen.getByText(message)).toBeTruthy();
    expect(screen.queryByText('Call front desk')).toBeNull();
  });

  test('is told on the form too', async () => {
    serve('+91 44 5550 0100', '/auth/register');
    await openForm();
    await fillIn();
    await press('Register');
    expect(screen.getByText(message)).toBeTruthy();
    expect(screen.getByRole('button', { name: 'Call front desk, +91 44 5550 0100' })).toBeTruthy();
  });
});

test('cancel returns to the phone screen', async () => {
  await openForm();
  await press('Cancel');
  expect(screen.getByLabelText('Mobile number')).toBeTruthy();
  expect(screen.getByText('Enter your mobile number')).toBeTruthy();
});

test('the screen cannot be opened without a verified number', async () => {
  await renderRouter(routes, { initialUrl: '/register' });
  await settle();
  expect(screen.getByLabelText('Mobile number')).toBeTruthy();
});

test('before signing in the texts are in the language of the phone', async () => {
  jest.useRealTimers();
  jest.spyOn(Intl.DateTimeFormat.prototype, 'resolvedOptions').mockReturnValue({ locale: 'ta-IN' } as Intl.ResolvedDateTimeFormatOptions);
  expect(language.phoneLanguage()).toBe('ta');
  jest.spyOn(language, 'phoneLanguage').mockReturnValue('ta'); // renderRouter's fake timers replace Intl
  await renderRouter(routes, { initialUrl: '/' });
  await settle();
  expect(screen.getByText(translate('ta', 'enterMobileNumber'))).toBeTruthy();
});

test('every text of the registration is translated', () => {
  const keys: TextKey[] = [
    'enterMobileNumber', 'welcome', 'registrationNote', 'register', 'registered', 'nameOnlyLetters',
    'registrationExpired', 'registrationLimit', 'registrationInvalid', 'registrationOffline', 'registrationFailed',
    'recordInactive', 'callFrontDesk', 'firstName', 'lastName', 'optional', 'dateOfBirth', 'chooseDate', 'gender', 'male', 'female', 'otherGender',
    'enterFirstName', 'nameNeedsLetters', 'enterDateOfBirth', 'dateInFuture', 'dateTooOld', 'chooseGender',
    'cancel', 'done', 'close',
  ];
  for (const code of ['ta', 'hi', 'te', 'ml', 'kn', 'ur'] as const) {
    for (const key of keys) expect([code, key, translate(code, key)]).not.toEqual([code, key, translate('en', key)]);
    expect(translate(code, 'registered', { id: 'X1' })).toContain('X1');
  }
});

test('names can only have letters', () => {
  const values = { firstName: 'Asha', lastName: '', dateOfBirth: '1991-04-23', gender: 'Female', relationship: null } as const;
  for (const firstName of ['R2', 'a@b', 'x/y']) expect(checkRegistration({ ...values, firstName }).firstName).toBe('nameOnlyLetters');
  for (const firstName of ["O'Neil-Rao Jr.", 'மீனாட்சி']) expect(checkRegistration({ ...values, firstName })).toEqual({});
});
