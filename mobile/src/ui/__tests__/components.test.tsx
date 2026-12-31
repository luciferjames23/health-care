import { fireEvent, render, screen } from '@testing-library/react-native';
import { StyleSheet, Text } from 'react-native';
import { SafeAreaProvider } from 'react-native-safe-area-context';

import { LanguageProvider } from '../../i18n/LanguageContext';
import { translate } from '../../i18n/strings';
import { saveHospital } from '../../storage/hospitalConfig';
import * as languageStorage from '../../storage/chatLanguage';
import {
  Avatar, Badge, Button, Card, Chip, DevLine, Divider, EmptyState, ErrorBanner, FormField, IconButton, initials,
  ListGroup, ListRow, ScreenHeader, SectionTitle, palette, SkeletonCard, ThemeProvider, tones,
} from '..';

jest.mock('@expo/vector-icons/Ionicons', () => 'Icon');
jest.mock('expo-secure-store', () => {
  const store = new Map<string, string>();
  return {
    getItemAsync: async (key: string) => store.get(key) ?? null,
    setItemAsync: async (key: string, value: string) => void store.set(key, value),
    deleteItemAsync: async (key: string) => void store.delete(key),
  };
});

const release = (run: () => Promise<void>) => async () => {
  const globals = globalThis as unknown as { __DEV__: boolean };
  globals.__DEV__ = false;
  try {
    await run();
  } finally {
    globals.__DEV__ = true;
  }
};
const styleOf = (name: string) => StyleSheet.flatten(screen.getByRole('button', { name }).props.style);
const press = jest.fn();
beforeEach(() => press.mockReset());

test.each(['primary', 'secondary', 'danger', 'text'] as const)('a %s button is large enough and can be tapped', async (variant) => {
  await render(<Button title="Save" variant={variant} onPress={press} />);
  expect(styleOf('Save').minHeight).toBeGreaterThanOrEqual(48);
  await fireEvent.press(screen.getByRole('button', { name: 'Save' }));
  expect(press).toHaveBeenCalledTimes(1);
});

test('a button that is loading is busy and cannot be tapped', async () => {
  await render(<Button title="Save" loading onPress={press} />);
  const button = screen.getByRole('button', { name: 'Save' });
  expect(button).toBeDisabled();
  expect(button).toBeBusy();
  await fireEvent.press(button);
  expect(press).not.toHaveBeenCalled();
});

test('an icon button has a name and is large enough', async () => {
  await render(<IconButton icon="call" label="Call" onPress={press} />);
  expect(styleOf('Call')).toMatchObject({ minWidth: 48, minHeight: 48 });
  await fireEvent.press(screen.getByRole('button', { name: 'Call' }));
  expect(press).toHaveBeenCalled();
});

test('a chip says that it is chosen', async () => {
  await render(<Chip label="9:00 am" chosen onPress={press} />);
  expect(screen.getByRole('button', { name: '9:00 am' })).toBeSelected();
  expect(styleOf('9:00 am').minHeight).toBeGreaterThanOrEqual(48);
});

test('a compact chip keeps an area of 48 dp', async () => {
  await render(<Chip label="Asha" accessibilityLabel="Change patient" compact opensList onPress={press} />);
  const chip = screen.getByRole('button', { name: 'Change patient' });
  expect(styleOf('Change patient').minHeight + 2 * chip.props.hitSlop).toBeGreaterThanOrEqual(48);
});

test.each([
  ['Dr. Asha Rao', 'AR'], ['asha', 'A'], ['Asha Devi Rao', 'AR'], ['Dr.Test', 'T'], ['', ''], ['  ', ''], ['ஆஷா ராவ்', 'ஆர'],
])('the initials of "%s" are "%s"', (name, expected) => {
  expect(initials(name)).toBe(expected);
});

test('the avatar is not read aloud: the name is next to it', async () => {
  await render(<Avatar name="Asha Rao" />);
  expect(screen.queryByText('AR')).toBeNull();
  expect(screen.getByText('AR', { includeHiddenElements: true })).toBeTruthy();
});

test('a badge has the colours of its status', async () => {
  await render(<Badge label="Paid" tone="success" />);
  expect(screen.getByText('Paid')).toHaveStyle({ color: tones.success.color, backgroundColor: tones.success.background });
});

test('a row opens, an empty state has an action, an error can be retried', async () => {
  const [open, book, retry] = [jest.fn(), jest.fn(), jest.fn()];
  await render(
    <Card>
      <SectionTitle>More</SectionTitle>
      <ListRow title="Language" subtitle="English" icon="language" onPress={open} />
      <Divider />
      <EmptyState text="Nothing yet" action={{ title: 'Book', onPress: book }} />
      <ErrorBanner text="No connection" onRetry={retry} />
    </Card>,
  );
  expect(screen.getByRole('header', { name: 'More' })).toBeTruthy();
  for (const name of ['Language', 'Book', 'Try again']) await fireEvent.press(screen.getByRole('button', { name }));
  for (const text of ['English', 'Nothing yet', 'No connection']) expect(screen.getByText(text)).toBeTruthy();
  for (const tapped of [open, book, retry]) expect(tapped).toHaveBeenCalledTimes(1);
});

test('cards that are loading say so once', async () => {
  await render(<SkeletonCard count={3} />);
  expect(screen.getByRole('progressbar', { name: 'Loading' })).toBeTruthy();
});

test('a field has its label above and its error below', async () => {
  const change = jest.fn();
  await render(<FormField label="First name" optional error="Enter the first name" onChangeText={change} />);
  expect(screen.getByText('First name (optional)')).toBeTruthy();
  expect(screen.getByText('Enter the first name')).toBeTruthy();
  await fireEvent.changeText(screen.getByLabelText('First name'), 'Asha');
  expect(change).toHaveBeenCalledWith('Asha');
});

const insets = { frame: { x: 0, y: 0, width: 360, height: 700 }, insets: { top: 24, left: 0, right: 0, bottom: 0 } };

test.each(['en', 'ur'] as const)('the back button of a header points the right way: %s', async (language) => {
  await languageStorage.saveChatLanguage(language);
  await render(
    <LanguageProvider>
      <SafeAreaProvider initialMetrics={insets}>
        <ScreenHeader title="1" onBack={press} />
      </SafeAreaProvider>
    </LanguageProvider>,
  );
  const back = await screen.findByRole('button', { name: translate(language, 'back') });
  expect(JSON.stringify(screen.toJSON())).toContain(language === 'ur' ? 'arrow-forward' : 'arrow-back');
  await fireEvent.press(back);
  expect(press).toHaveBeenCalled();
  await languageStorage.clearLanguage();
});

test("the hospital's saved colour is on the buttons", async () => {
  await saveHospital({ name: 'Hospital', primary_color: '#1D4ED8', languages: [] });
  await render(
    <ThemeProvider>
      <Button title="Save" onPress={press} />
    </ThemeProvider>,
  );
  expect(styleOf('Save').backgroundColor).toBe('#1D4ED8');
});

test('a line for developers is there in development', async () => {
  await render(<DevLine>Build 1</DevLine>);
  expect(screen.getByText('Build 1')).toBeTruthy();
});

test('a line for developers is not in a release build', release(async () => {
  await render(
    <>
      <DevLine>Build 1</DevLine>
      <Text>Shown</Text>
    </>,
  );
  expect(screen.getByText('Shown')).toBeTruthy();
  expect(screen.queryByText(/Build/)).toBeNull();
}));

test('rows of a group can be tapped, and empty places have no line', async () => {
  await render(
    <ListGroup>
      <ListRow flat title="Language" onPress={press} />
      {false}
      <ListRow flat danger title="Sign out" onPress={press} />
    </ListGroup>,
  );
  expect(screen.getByText('Sign out')).toHaveStyle({ color: palette.danger });
  for (const name of ['Language', 'Sign out']) {
    expect(styleOf(name).minHeight).toBeGreaterThanOrEqual(48);
    await fireEvent.press(screen.getByRole('button', { name }));
  }
  expect(press).toHaveBeenCalledTimes(2);
});
