import { act, fireEvent, render, screen, waitFor } from '@testing-library/react-native';
import { AxiosError, type AxiosAdapter, type AxiosResponse } from 'axios';

import { AccountProvider } from '../account/AccountContext';
import { api, publicApi } from '../api/client';
import HomeScreen from '../app/(tabs)/index';
import { AuthProvider } from '../auth/AuthContext';
import { HospitalProvider } from '../hospital/HospitalContext';
import { PatientProvider } from '../patients/PatientContext';
import { getTokens, saveTokens } from '../storage/tokens';

jest.mock('../config', () => ({ API_BASE_URL: 'https://api.test', DEV_BUILD: 'test' }));
jest.mock('@expo/vector-icons/Ionicons', () => 'Icon');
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

const HOSPITAL = { name: 'Hospital', primary_color: '#000000', languages: [] };
const patientsNamed = (name: string) => ({ patients: [{ id: 1, name, relationship: 'SELF', is_self: true }] });

const getHospital = jest.fn<Promise<AxiosResponse>, [Request]>();
const getPatients = jest.fn<Promise<AxiosResponse>, [Request]>();
const refresh = jest.fn<Promise<AxiosResponse>, [Request]>();

const button = () => screen.getByRole('button', { name: 'Reload patients' });
const expectReady = () => waitFor(() => expect(button()).toBeEnabled());

beforeEach(async () => {
  getPatients.mockReset().mockImplementation(async (config) => reply(config, 200, patientsNamed('First')));
  refresh.mockReset();
  getHospital.mockReset().mockImplementation(async (config) => reply(config, 200, HOSPITAL));
  // The first load fails, as with a bad connection at start.
  getHospital.mockImplementationOnce(async (config) => {
    throw new AxiosError('failed', AxiosError.ERR_NETWORK, config);
  });
  api.defaults.adapter = async (config) => {
    if (config.url === '/account') return reply(config, 200, { phone_last4: '3210', language: 'en' });
    return config.url === '/patients' ? getPatients(config) : getHospital(config);
  };
  publicApi.defaults.adapter = refresh;
  await saveTokens({ access_token: 'old', refresh_token: 'old-refresh' });

  // Opens like after an app restart: the list is loaded once by itself.
  await render(
    <AuthProvider>
      <AccountProvider>
        <PatientProvider>
          <HospitalProvider>
            <HomeScreen />
          </HospitalProvider>
        </PatientProvider>
      </AccountProvider>
    </AuthProvider>,
  );
  await screen.findByText('First - Self');
  await expectReady();
  getPatients.mockClear();
});

test('a tap sends one request, disables the button meanwhile, then shows the time', async () => {
  let finish = () => {};
  getPatients.mockImplementation(
    (config) => new Promise((resolve) => (finish = () => resolve(reply(config, 200, patientsNamed('Second'))))),
  );

  await fireEvent.press(button());
  await waitFor(() => expect(getPatients).toHaveBeenCalledTimes(1));
  expect(button()).toBeDisabled();
  await fireEvent.press(button());
  await act(async () => finish());

  expect(await screen.findByText('Second - Self')).toBeTruthy();
  await expectReady();
  expect(getPatients).toHaveBeenCalledTimes(1);
  expect(await screen.findByText(/^Updated \d{1,2}:\d{2} [ap]m$/)).toBeTruthy();
  expect(screen.getByText(/^Last request: 200, \d+ ms/)).toBeTruthy();
});

test('a 401 refreshes the session, retries and shows the list', async () => {
  getPatients.mockImplementation(async (config) =>
    config.headers.get('Authorization') === 'Bearer new'
      ? reply(config, 200, patientsNamed('Second'))
      : reply(config, 401, { error_code: 'UNAUTHORIZED', message: 'x' }),
  );
  refresh.mockImplementation(async (config) =>
    reply(config, 200, { access_token: 'new', refresh_token: 'new-refresh', expires_in: 1800 }),
  );

  await fireEvent.press(button());

  expect(await screen.findByText('Second - Self')).toBeTruthy();
  await expectReady();
  expect(refresh).toHaveBeenCalledTimes(1);
  expect(getPatients).toHaveBeenCalledTimes(2);
  expect(await screen.findByText(/^Updated/)).toBeTruthy();
});

test('a rejected refresh says the session expired and re-enables the button', async () => {
  const reject = async (config: Request) => reply(config, 401, { error_code: 'UNAUTHORIZED', message: 'x' });
  getPatients.mockImplementation(reject);
  refresh.mockImplementation(reject);

  await fireEvent.press(button());

  expect(await screen.findByText(/^Session expired/)).toBeTruthy();
  await expectReady();
  expect(await getTokens()).toBeNull();
});

test('a network failure shows the message, keeps the list and the session, and can be retried', async () => {
  await act(async () => screen.getByTestId('home-scroll').props.refreshControl.props.onRefresh()); // hospital details
  await screen.findByText(/^Updated/);
  getPatients.mockImplementationOnce(async (config) => {
    throw new AxiosError('failed', AxiosError.ERR_NETWORK, config);
  });
  await fireEvent.press(button());

  expect(await screen.findByText('Cannot reach the server. Check your internet connection and try again.')).toBeTruthy();
  await expectReady();
  expect(screen.getByText('First - Self')).toBeTruthy();
  expect(screen.queryByText(/^Updated/)).toBeNull();
  expect(await getTokens()).not.toBeNull();

  await fireEvent.press(button());
  expect(await screen.findByText(/^Updated/)).toBeTruthy();
  expect(screen.queryByText('Cannot reach the server. Check your internet connection and try again.')).toBeNull();
});

test('pull-to-refresh loads the patients and retries hospital details that failed', async () => {
  await act(async () => screen.getByTestId('home-scroll').props.refreshControl.props.onRefresh());

  expect(getPatients).toHaveBeenCalledTimes(1);
  expect(screen.getByText('Hospital')).toBeTruthy();
  expect(screen.getByTestId('home-scroll').props.refreshControl.props.refreshing).toBe(false);
});
