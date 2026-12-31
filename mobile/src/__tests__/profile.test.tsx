import { act, fireEvent, screen, within } from '@testing-library/react-native';
import { AxiosError, type AxiosAdapter, type AxiosResponse } from 'axios';
import { router } from 'expo-router';
import { renderRouter } from 'expo-router/testing-library';
import { AppState, StyleSheet } from 'react-native';

import { api, publicApi } from '../api/client';
import type { ChatLanguage } from '../api/types';
import { translate, type TextKey } from '../i18n/strings';
import { ageText, checkMember, findDuplicate, type MemberValues } from '../patients/family';
import * as languageStorage from '../storage/chatLanguage';
import { clearSelectedPatientId } from '../storage/selectedPatient';
import { clearTokens, getTokens, saveTokens } from '../storage/tokens';
import { routes } from '../testUtils/routes';

jest.mock('../config', () => ({ API_BASE_URL: 'https://api.test', DEV_BUILD: 'test' }));
jest.mock('@expo/vector-icons/Ionicons', () => 'Icon');
jest.mock('@react-native-community/datetimepicker', () => 'DatePicker');
jest.mock('expo-constants', () => {
  const actual = jest.requireActual('expo-constants');
  const expoConfig = { version: '1.2.3', ios: { buildNumber: '45' }, android: { versionCode: 45 } };
  return { ...actual, __esModule: true, default: Object.create(actual.default, { expoConfig: { value: expoConfig } }) };
});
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
interface TestPatient {
  id: number;
  patient_code: string;
  first_name: string;
  last_name: string;
  name: string;
  relationship: string;
  is_self: boolean;
  date_of_birth: string;
  gender: string;
}

function patient(id: number, first: string, relationship: string, date_of_birth: string, gender = 'Female') {
  return {
    id, patient_code: `PT0000${id}`, first_name: first, last_name: 'Test', name: `${first} Test`, relationship,
    is_self: relationship === 'SELF', date_of_birth, gender,
  };
}
function reply(config: Request, status: number, data: unknown): AxiosResponse {
  const response = { config, status, data, statusText: '', headers: {} } as AxiosResponse;
  if (status >= 400) throw new AxiosError('failed', undefined, config, null, response);
  return response;
}

/** The server. Its language stays when the app signs out. */
const { clearLanguage, forgetLastLanguage, getChatLanguage, saveChatLanguage, saveServerLanguage } = languageStorage;
let people: TestPatient[];
let serverLanguage: ChatLanguage;
let offline: (config: Request) => boolean;
let canEditSelf: boolean;
let coming: boolean;
let posts: unknown[];
let puts: { method?: string; url?: string; body: unknown }[];
let languagesSent: unknown[];
let refuse: { status: number; error_code: string; message: string } | null;

const server: AxiosAdapter = async (config) => {
  const url = config.url ?? '';
  if (offline(config)) throw new AxiosError('failed', AxiosError.ERR_NETWORK, config);
  const body = config.data ? JSON.parse(config.data) : null;
  if (url === '/account') {
    if (config.method === 'put') {
      languagesSent.push(body.language);
      serverLanguage = body.language;
    }
    return reply(config, 200, { phone_last4: '3210', language: serverLanguage, can_edit_self: canEditSelf });
  }
  if (url === '/patients') return reply(config, 200, { primary_patient_id: 1, patients: [...people] });
  if (url === '/patients/dependents') {
    posts.push(body);
    if (refuse) return reply(config, refuse.status, refuse);
    const added = { ...patient(9, body.first_name, body.relationship, body.date_of_birth, body.gender) };
    people.push({ ...added, last_name: body.last_name, name: `${body.first_name} ${body.last_name}`.trim() });
    return reply(config, 201, people[people.length - 1]);
  }
  const one = people.find(({ id }) => url === `/patients/${id}`);
  if (one) {
    if (config.method !== 'get') {
      puts.push({ method: config.method, url, body });
      if (refuse) return reply(config, refuse.status, refuse);
      Object.assign(one, body);
      one.name = `${one.first_name} ${one.last_name}`.trim();
    }
    return reply(config, 200, { ...one, has_coming_appointment: coming });
  }
  if (url === '/hospital/config') return reply(config, 200, { name: 'Hospital', primary_color: '#000000', languages: [] });
  if (url === '/auth/logout') return reply(config, 204, null);
  if (url === '/departments' || url.startsWith('/chat/history') || url.startsWith('/appointments')) {
    return reply(config, 200, []);
  }
  return reply(config, 404, { error_code: 'NOT_FOUND', message: url });
};

// renderRouter switches Jest to fake timers.
const settle = () => act(async () => void (await jest.advanceTimersByTimeAsync(1000)));
async function press(element: Parameters<typeof fireEvent.press>[0]) {
  await fireEvent.press(element);
  await settle();
}
const tap = (name: string | RegExp) => press(screen.getByRole('button', { name }));
/** Taps the button with this text in another language than English. */
const tapIn = (code: ChatLanguage, key: TextKey) => tap(translate(code, key));
const choose = (name: string) => press(screen.getByRole('radio', { name }));
async function open(initialUrl = '/profile') {
  await renderRouter(routes, { initialUrl });
  await settle();
}
async function pickDate(date: Date) {
  await tap(/^Date of birth/);
  await act(async () => screen.getByTestId('date-picker').props.onValueChange({}, date));
}
async function fillForm() {
  await fireEvent.changeText(screen.getByLabelText('First name'), ' Kavya ');
  await fireEvent.changeText(screen.getByLabelText('Last name'), 'Test');
  await pickDate(new Date(2018, 4, 4));
  await choose('Gender: Female');
  await choose('Relationship: Child');
}
const direction = () => StyleSheet.flatten(screen.getByTestId('direction').props.style).direction;

beforeEach(async () => {
  people = [patient(1, 'Owner', 'SELF', '1985-02-03', 'Male'), patient(2, 'Meena', 'SPOUSE', '1987-06-07')];
  serverLanguage = 'en';
  offline = () => false;
  canEditSelf = true;
  coming = false;
  posts = [];
  puts = [];
  languagesSent = [];
  refuse = null;
  api.defaults.adapter = server;
  await clearLanguage();
  await forgetLastLanguage();
  await clearSelectedPatientId();
  await saveTokens({ access_token: 'a', refresh_token: 'r' });
});

afterEach(async () => {
  jest.restoreAllMocks();
  await clearTokens();
});

// ── profile ──

test('the icon on Home opens the profile, which is not a tab', async () => {
  await open('/');
  expect(screen.queryByText('Sign out')).toBeNull();
  await tap('Open profile');

  expect(screen).toHavePathname('/profile');
  for (const text of ['Male', 'PT00001', '•••••• 3210', 'Version 1.2.3 (build 45)']) {
    expect(screen.getByText(text)).toBeTruthy();
  }
  expect(screen.getByText(/^Spouse · \d+ years · Patient ID: PT00002$/)).toBeTruthy();
  expect(screen.queryByRole('tab', { name: /profile/i })).toBeNull();

  await tap('Back to Home');
  expect(screen).toHavePathname('/');
});

test('an account without family members', async () => {
  people.pop();
  await open();
  expect(screen.getByText('No family members yet.')).toBeTruthy();
});

test('offline: an error and a retry, no crash', async () => {
  offline = () => true;
  await open();
  expect(screen.getByText('Cannot reach the server. Check your internet connection and try again.')).toBeTruthy();

  offline = (config) => config.url === '/account';
  await tap('Try again');
  expect(screen.getByText('PT00001')).toBeTruthy();
  expect(screen.getByText('Cannot reach the server. Check your internet connection and try again.')).toBeTruthy(); // the mobile number

  offline = () => false;
  await tap('Try again');
  expect(screen.getByText('•••••• 3210')).toBeTruthy();
  expect(screen.queryByText('Cannot reach the server. Check your internet connection and try again.')).toBeNull();
});

test('an expired access token is refreshed', async () => {
  publicApi.defaults.adapter = async (config) =>
    reply(config, 200, { access_token: 'new', refresh_token: 'r2', expires_in: 900 });
  api.defaults.adapter = async (config) =>
    config.headers.get('Authorization') === 'Bearer new'
      ? server(config)
      : reply(config, 401, { error_code: 'UNAUTHORIZED', message: 'x' });
  await open();
  expect(screen.getByText('•••••• 3210')).toBeTruthy();
  expect(screen.getByText('PT00001')).toBeTruthy();
});

test('sign out asks first', async () => {
  await open();
  await tap('Sign out');
  await tap('Stay signed in');
  expect(await getTokens()).not.toBeNull();

  await tap('Sign out');
  await tap('Yes, sign out');
  expect(screen.getByLabelText('Mobile number')).toBeTruthy();
  expect(await getTokens()).toBeNull();
});

// ── add and edit ──

test('a new member appears in the profile, on Home and in every patient switcher', async () => {
  await open('/');
  await tap('Open profile');
  await tap('Add family member');
  await fillForm();
  await tap('Save');

  expect(posts).toEqual([
    { first_name: 'Kavya', last_name: 'Test', date_of_birth: '2018-05-04', gender: 'Female', relationship: 'CHILD' },
  ]);
  expect(screen).toHavePathname('/profile');
  expect(screen.getByText('Family member added.')).toBeTruthy();
  expect(screen.getByRole('button', { name: 'Kavya Test' })).toBeTruthy();

  for (const path of ['/', '/book', '/appointments', '/chat'] as const) {
    await act(async () => router.navigate(path));
    await settle();
    await press(screen.getAllByRole('button', { name: 'Change patient' }).at(-1)!);
    expect(screen.getAllByRole('radio', { name: 'Kavya Test' }).length).toBeGreaterThan(0);
    await tap('Close');
  }
});

test('a new member appears although the list cannot be loaded again', async () => {
  await open('/profile/add');
  await fillForm();
  offline = (config) => config.url === '/patients';
  await tap('Save');
  expect(screen.getByRole('button', { name: 'Kavya Test' })).toBeTruthy();
});

test('an incomplete form is not sent', async () => {
  await open('/profile/add');
  await tap('Save');
  for (const text of ['Enter the first name', 'Choose the date of birth', 'Choose the gender', 'Choose the relationship']) {
    expect(screen.getByText(text)).toBeTruthy();
  }
  await fireEvent.changeText(screen.getByLabelText('First name'), '123');
  expect(screen.getByText('The name must contain letters')).toBeTruthy();
  await pickDate(new Date(Date.now() + 2 * 86400000));
  expect(screen.getByText('The date of birth cannot be in the future')).toBeTruthy();
  expect(posts).toEqual([]);
});

test('the date picker does not offer future dates', async () => {
  await open('/profile/add');
  await tap('Date of birth');
  expect(screen.getByTestId('date-picker').props.maximumDate.getTime()).toBeLessThanOrEqual(Date.now());
});

test('someone who is already in the account is refused, here and by the server', async () => {
  await open('/profile/add');
  await fillForm();
  people.push(patient(5, 'Kavya', 'DAUGHTER', '2018-05-04')); // added on another phone meanwhile
  refuse = { status: 200, ...people[2] } as never;
  await tap('Save');
  expect(posts).toHaveLength(1);
  expect(screen.getByText('This person is already in your account.')).toBeTruthy();
  expect(screen).toHavePathname('/profile/add');

  await tap('Save'); // now this phone knows it too
  expect(posts).toHaveLength(1);
  expect(screen.getByText('This person is already in your account.')).toBeTruthy();
});

test('six family members is the limit', async () => {
  for (let id = 3; id <= 7; id += 1) people.push(patient(id, `Member${'ABCDE'[id - 3]}`, 'OTHER', '2000-01-01'));
  await open();
  expect(screen.getByText(/^You can add up to 6 family members/)).toBeTruthy();
  expect(screen.queryByRole('button', { name: 'Add family member' })).toBeNull();
});

test("the server's limit is shown, and the form stays", async () => {
  refuse = { status: 409, error_code: 'DEPENDENT_LIMIT', message: 'You can add up to 6 family members' };
  await open('/profile/add');
  await fillForm();
  await tap('Save');
  expect(screen.getByText(/^You can add up to 6 family members/)).toBeTruthy();
  expect(screen.getByLabelText('First name').props.value).toBe(' Kavya ');
});

test('a family member can be edited, but not the patient ID', async () => {
  await open();
  await tap('Meena Test');
  expect(screen.getByText('PT00002')).toBeTruthy();
  expect(screen.getByRole('radio', { name: 'Relationship: Spouse' })).toBeChecked();
  await fireEvent.changeText(screen.getByLabelText('First name'), 'Mina');
  await tap('Save');

  expect(puts).toEqual([
    { method: 'put', url: '/patients/2', body: { first_name: 'Mina' } }, // only what changed
  ]);
  expect(screen.getByText('Changes saved.')).toBeTruthy();
  expect(screen.getByRole('button', { name: 'Mina Test' })).toBeTruthy();
});

test('the Save button stays below the form, so that it is always visible', async () => {
  await open('/profile/edit/2');
  expect(within(screen.getByTestId('form-footer')).getByRole('button', { name: 'Save' })).toBeEnabled();
  expect(within(screen.getByTestId('member-form')).queryByRole('button', { name: 'Save' })).toBeNull();
});

test('a field that was left shows what is wrong with it, before saving', async () => {
  await open('/profile/add');
  await fireEvent.changeText(screen.getByLabelText('First name'), '123');
  expect(screen.queryByText('The name must contain letters')).toBeNull();
  await fireEvent(screen.getByLabelText('First name'), 'blur');
  expect(screen.getByText('The name must contain letters')).toBeTruthy();
  expect(screen.queryByText('Choose the gender')).toBeNull();
});

test('the profile leads to Help', async () => {
  await open();
  await tap('Help');
  expect(screen).toHavePathname('/help');
});

test('own details: edited with a confirm step, and the new name is on every screen', async () => {
  coming = true;
  await open();
  await tap('Edit');
  expect(screen).toHavePathname('/profile/edit/1');
  expect(screen.getByText('To change your mobile number, contact the hospital front desk')).toBeTruthy();
  expect(screen.getByText(/The hospital desk will see the updated details/)).toBeTruthy();
  expect(screen.queryByRole('radio', { name: /^Relationship/ })).toBeNull();

  await fireEvent.changeText(screen.getByLabelText('First name'), 'Renamed');
  await pickDate(new Date(1985, 1, 4));
  await tap('Save');
  expect(screen.getByText('This updates your hospital record. Continue?')).toBeTruthy();
  await tap('Cancel');
  expect(puts).toEqual([]);

  await tap('Save');
  await tap('Continue');
  expect(puts).toEqual([
    { method: 'patch', url: '/patients/1', body: { first_name: 'Renamed', date_of_birth: '1985-02-04' } },
  ]);
  expect(screen).toHavePathname('/profile');
  expect(screen.getByText('Changes saved.')).toBeTruthy();
  for (const path of ['/', '/chat', '/book', '/appointments'] as const) {
    await act(async () => router.navigate(path));
    await settle();
    const headers = screen.getAllByRole('button', { name: 'Change patient' });
    expect(within(headers.at(-1)!).getByText('Renamed Test')).toBeTruthy();
    expect(screen.queryByText(/Owner Test/)).toBeNull();
  }
});

test('a new name alone needs no confirm step, and saving nothing sends nothing', async () => {
  await open('/profile/edit/1');
  await tap('Save');
  expect(puts).toEqual([]);
  expect(screen).toHavePathname('/profile');

  await tap('Edit');
  expect(screen.queryByText(/The hospital desk will see/)).toBeNull();
  await fireEvent.changeText(screen.getByLabelText('First name'), 'Renamed');
  await tap('Save');
  expect(puts).toHaveLength(1);
});

test('own details cannot be edited when the hospital has switched it off', async () => {
  canEditSelf = false;
  await open();
  expect(screen.getByText('PT00001')).toBeTruthy();
  expect(screen.queryByRole('button', { name: 'Edit' })).toBeNull();
  await act(async () => router.navigate('/profile/edit/1'));
  await settle();
  expect(screen.getByText(/^Your details cannot be changed in the app/)).toBeTruthy();
  expect(screen.queryByLabelText('First name')).toBeNull();
});

test('switched off while the form is open', async () => {
  await open('/profile/edit/1');
  canEditSelf = false;
  refuse = { status: 403, error_code: 'SELF_EDIT_DISABLED', message: 'server text' };
  await fireEvent.changeText(screen.getByLabelText('First name'), 'Renamed');
  await tap('Save');
  expect(screen.getByText(/^Your details cannot be changed in the app/)).toBeTruthy();
});

test('offline while saving: the message is shown, the form stays, and a retry works', async () => {
  await open('/profile/edit/1');
  await fireEvent.changeText(screen.getByLabelText('First name'), 'Renamed');
  offline = () => true;
  await tap('Save');
  expect(screen.getByText('Cannot reach the server. Check your internet connection and try again.')).toBeTruthy();
  expect(screen.getByLabelText('First name').props.value).toBe('Renamed');
  offline = () => false;
  await tap('Save');
  expect(screen.getByText('Changes saved.')).toBeTruthy();
});

test('the relationship of a family member can be changed, and the row shows it', async () => {
  people.push(patient(3, 'Kavya', 'DAUGHTER', '2018-05-04'), patient(4, 'Blank', 'FAMILY', '2000-01-01'));
  await open();
  expect(screen.getByText(/^Child · \d+ years · Patient ID: PT00003$/)).toBeTruthy();
  expect(screen.getByText(/^Family member · \d+ years · Patient ID: PT00004$/)).toBeTruthy();

  await tap('Blank Test');
  await choose('Relationship: Parent');
  await tap('Save');
  expect(puts).toEqual([{ method: 'put', url: '/patients/4', body: { relationship: 'PARENT' } }]);
  expect(screen.getByText(/^Parent · \d+ years · Patient ID: PT00004$/)).toBeTruthy();
});

test('an edit cannot make two patients the same', async () => {
  await open('/profile/edit/2');
  await fireEvent.changeText(screen.getByLabelText('First name'), 'owner');
  await pickDate(new Date(1985, 1, 3));
  await tap('Save');
  expect(screen.getByText('This person is already in your account.')).toBeTruthy();
  expect(puts).toEqual([]);
});

// ── language ──

test('the profile and the chat have the same language', async () => {
  await open();
  await tap('Language');
  await choose('தமிழ்');
  expect(languagesSent).toEqual(['ta']);
  expect(await getChatLanguage()).toBe('ta');

  await act(async () => router.navigate('/chat'));
  await settle();
  await tap(translate('ta', 'chatLanguage', { language: 'தமிழ்' }));
  await choose('हिन्दी');
  expect(languagesSent).toEqual(['ta', 'hi']);
  await act(async () => router.navigate('/profile'));
  await settle();
  expect(within(screen.getByRole('button', { name: translate('hi', 'language') })).getByText('हिन्दी')).toBeTruthy();
});

test('the language comes back after signing out and in', async () => {
  await open();
  await tap('Language');
  await choose('தமிழ்');
  await tapIn('ta', 'signOut');
  await tapIn('ta', 'signOutConfirm');
  expect(await getChatLanguage()).toBeNull(); // the next account has its own

  jest.spyOn(publicApi, 'post').mockImplementation(async (url) =>
    url === '/auth/otp/request'
      ? { data: { expires_in: 300, resend_after: 30 } }
      : { data: { access_token: 'b', refresh_token: 's', patients: [...people] } },
  );
  // The sign-in screens keep the last language.
  await fireEvent.changeText(screen.getByLabelText(translate('ta', 'mobileNumber')), '9876543210');
  await tapIn('ta', 'sendCode');
  await fireEvent.changeText(screen.getByLabelText(translate('ta', 'sixDigitCode')), '123456');
  await tapIn('ta', 'verify');

  await act(async () => router.navigate('/chat'));
  await settle();
  expect(screen.getByRole('button', { name: translate('ta', 'chatLanguage', { language: 'தமிழ்' }) })).toBeTruthy();
  expect(languagesSent).toEqual(['ta']);
});

test('a language chosen offline is kept and sent when the app is opened again', async () => {
  let toForeground: (state: 'active') => void = () => {};
  jest.spyOn(AppState, 'addEventListener').mockImplementation((_, listener) => {
    toForeground = listener as typeof toForeground;
    return { remove: () => {} };
  });
  offline = (config) => config.url === '/account';
  await open();
  await tap('Language');
  await choose('తెలుగు');
  expect(screen.getByText(translate('te', 'languageNotSaved'))).toBeTruthy();
  expect(await getChatLanguage()).toBe('te');

  offline = () => false;
  await act(async () => toForeground('active'));
  await settle();
  expect(serverLanguage).toBe('te');
  expect(screen.queryByText(translate('te', 'languageNotSaved'))).toBeNull();
});

test("a choice that was not sent wins after a restart, otherwise the server's language does", async () => {
  await saveChatLanguage('ml');
  await saveServerLanguage('en');
  await open();
  expect(serverLanguage).toBe('ml');
  await screen.unmount();

  serverLanguage = 'kn'; // changed on another phone
  await open();
  expect(within(screen.getByRole('button', { name: translate('kn', 'language') })).getByText('ಕನ್ನಡ')).toBeTruthy();
  expect(await getChatLanguage()).toBe('kn');
  expect(languagesSent).toEqual(['ml']);
});

test('two quick choices: the last one is saved', async () => {
  let finish = () => {};
  let held = false;
  api.defaults.adapter = async (config) => {
    if (config.method === 'put' && config.url === '/account' && !held) {
      held = true;
      await new Promise<void>((resolve) => (finish = resolve));
    }
    return server(config);
  };
  await open();
  await tap('Language');
  await choose('தமிழ்');
  await tapIn('ta', 'language');
  await choose('हिन्दी');
  await act(async () => finish());
  await settle();
  expect(languagesSent).toEqual(['ta', 'hi']);
  expect(await getChatLanguage()).toBe('hi');
  expect(within(screen.getByRole('button', { name: translate('hi', 'language') })).getByText('हिन्दी')).toBeTruthy();
});

test('Urdu turns the screens around, every screen still opens, and English turns them back', async () => {
  await open();
  expect(direction()).toBe('ltr');
  await tap('Language');
  await choose('اردو');
  expect(direction()).toBe('rtl');
  expect(screen.getByText(/^شریک حیات/)).toBeTruthy(); // a word that is translated already

  for (const path of ['/', '/book', '/appointments', '/chat', '/profile/add', '/profile/edit/2', '/help', '/help/callback', '/profile'] as const) {
    await act(async () => router.navigate(path));
    await settle();
    expect(screen).toHavePathname(path);
  }
  await tapIn('ur', 'language');
  await choose('English');
  expect(direction()).toBe('ltr');

  await tap('Language');
  await choose('اردو');
  await tapIn('ur', 'signOut');
  await tapIn('ur', 'signOutConfirm');
  // The sign-in screen stays in the last language.
  expect(screen.getByLabelText(translate('ur', 'mobileNumber'))).toBeTruthy();
  expect(direction()).toBe('rtl');
});

test('without a choice the app is in the language of the phone, and nothing is sent', async () => {
  jest.spyOn(languageStorage, 'phoneLanguage').mockReturnValue('ml');
  await open();
  expect(within(screen.getByRole('button', { name: translate('ml', 'language') })).getByText('മലയാളം')).toBeTruthy();
  expect(languagesSent).toEqual([]);
});

// ── rules ──

const VALID: MemberValues = {
  firstName: 'Kavya', lastName: '', dateOfBirth: '2018-05-04', gender: 'Female', relationship: 'CHILD',
};
const TODAY = new Date(2026, 11, 16);

test('what the form accepts', () => {
  const check = (part: Partial<MemberValues>) => checkMember({ ...VALID, ...part }, true, TODAY);
  expect(check({})).toEqual({});
  expect(check({ firstName: 'காவ்யா', dateOfBirth: '2026-12-16' })).toEqual({});
  expect(check({ firstName: '  ' })).toEqual({ firstName: 'enterFirstName' });
  expect(check({ lastName: '-12-' })).toEqual({ lastName: 'nameNeedsLetters' });
  expect(check({ dateOfBirth: '2026-12-17' })).toEqual({ dateOfBirth: 'dateInFuture' });
  expect(check({ dateOfBirth: '1906-12-16' })).toEqual({});
  expect(check({ dateOfBirth: '1906-12-15' })).toEqual({ dateOfBirth: 'dateTooOld' });
});

test('a duplicate has the same name and date of birth, and is not the edited patient itself', () => {
  const others = [{ id: 5, name: 'kavya', relationship: 'DAUGHTER', is_self: false, date_of_birth: '2018-05-04' }];
  expect(findDuplicate(VALID, others)?.id).toBe(5);
  expect(findDuplicate(VALID, others, 5)).toBeUndefined();
  expect(findDuplicate({ ...VALID, dateOfBirth: '2018-05-05' }, others)).toBeUndefined();
});

test.each([
  ['1985-12-16', '41 years'], ['1985-12-17', '40 years'], ['2025-12-16', '1 year'], ['2026-06-20', '5 months'],
  ['2026-12-01', 'Under 1 month'], [null, 'Not available'],
])('age of someone born on %s: %s', (born, expected) => {
  expect(ageText(born, (key, values) => translate('en', key, values), TODAY)).toBe(expected);
});
