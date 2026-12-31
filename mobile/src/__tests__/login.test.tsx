import { fireEvent, render, screen } from '@testing-library/react-native';

import PhoneScreen from '../app/login';

const mockPost = jest.fn();
jest.mock('@expo/vector-icons/Ionicons', () => 'Icon');
jest.mock('expo-router', () => ({ useRouter: () => ({ push: jest.fn() }) }));
jest.mock('../config', () => ({ API_BASE_URL: '', API_URL_PROBLEM: 'missing', API_URL_STATUS: 'missing', DEV_BUILD: 'test' }));
jest.mock('../api/client', () => ({ publicApi: { post: (...args: unknown[]) => mockPost(...args) } }));
jest.mock('../auth/AuthContext', () => ({ useAuth: () => ({ sessionExpired: false }) }));

test('a build without a server address says so and sends nothing', async () => {
  await render(<PhoneScreen />);
  expect(screen.getByText(/the server address is missing/)).toBeTruthy();
  await fireEvent.changeText(screen.getByLabelText('Mobile number'), '5550100');
  await fireEvent.press(screen.getByText('Send code'));
  expect(mockPost).not.toHaveBeenCalled();
});
