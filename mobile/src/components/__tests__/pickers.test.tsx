import { fireEvent, render, screen } from '@testing-library/react-native';

import * as language from '../../storage/chatLanguage';
import { ChipGrid } from '../ChipGrid';
import { DateStrip } from '../DateStrip';
import { Notice } from '../Notice';

jest.mock('@expo/vector-icons/Ionicons', () => 'Icon');
jest.mock('expo-secure-store', () => ({}));

const DATES = ['2026-12-18', '2026-12-19'];
const order = () => screen.getAllByRole('button').map((day) => day.props.accessibilityLabel);

afterEach(() => jest.restoreAllMocks());

test('the strip names every day in full and marks the chosen one', async () => {
  const choose = jest.fn();
  await render(<DateStrip dates={DATES} chosen={DATES[0]} onChoose={choose} />);
  expect(order()).toEqual(['Fri 18 Dec', 'Sat 19 Dec']);
  expect(screen.getByRole('button', { name: 'Fri 18 Dec' })).toBeSelected();
  await fireEvent.press(screen.getByRole('button', { name: 'Sat 19 Dec' }));
  expect(choose).toHaveBeenCalledWith('2026-12-19');
});

test('in Urdu the first day is on the right', async () => {
  jest.spyOn(language, 'phoneLanguage').mockReturnValue('ur');
  await render(<DateStrip dates={DATES} chosen={null} onChoose={jest.fn()} />);
  expect(order()[1]).toContain('18');
});

test('a disabled grid cannot be tapped', async () => {
  const onPress = jest.fn();
  await render(<ChipGrid inRow={3} disabled chips={[{ key: 'a', label: '9:00 am', chosen: true, onPress }]} />);
  const chip = screen.getByRole('button', { name: '9:00 am' });
  expect(chip).toBeSelected();
  await fireEvent.press(chip);
  expect(onPress).not.toHaveBeenCalled();
});

test('a notice is read aloud when it appears', async () => {
  await render(<Notice tone="success" text="Saved" />);
  expect(screen.getByText('Saved').props.accessibilityLiveRegion).toBe('polite');
});
