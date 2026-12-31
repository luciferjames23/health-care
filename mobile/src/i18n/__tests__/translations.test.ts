/// <reference types="node" />
import { readdirSync, readFileSync, writeFileSync } from 'fs';
import { join, relative } from 'path';

import { formatAmount, formatClock, formatDate, formatDay } from '../../formatDate';
import { hardCodedTexts } from '../../testUtils/hardCodedTexts';
import { translationReview } from '../../testUtils/translationReview';
import { en, numberText, translate, translations, type TextKey, type Translate } from '../strings';

jest.mock('expo-secure-store', () => ({}));

const SRC = join(__dirname, '../..');
const REVIEW = join(SRC, '../TRANSLATION_REVIEW.md');
const keys = Object.keys(en) as TextKey[];
const codes = ['ta', 'hi', 'te', 'ml', 'kn', 'ur'] as const;
const SCRIPTS = {
  ta: /\p{Script=Tamil}/u, hi: /\p{Script=Devanagari}/u, te: /\p{Script=Telugu}/u,
  ml: /\p{Script=Malayalam}/u, kn: /\p{Script=Kannada}/u, ur: /\p{Script=Arabic}/u,
};
/** Only a pattern: the words are filled in. */
const PATTERNS: TextKey[] = ['dateShort', 'dateLong', 'timeAm', 'timePm'];
const marks = (text: string) => (text.match(/\{\w+\}/g) ?? []).sort();

describe.each(codes)('%s', (code) => {
  const texts: Record<string, string> = translations[code];

  test('has every key and no others', () => {
    expect(Object.keys(texts).sort()).toEqual([...keys].sort());
  });

  test('every text is translated, in its own script', () => {
    const wrong = keys.filter((key) => !PATTERNS.includes(key) && !SCRIPTS[code].test(texts[key] ?? ''));
    expect(wrong).toEqual([]);
  });

  test('every text has only its own script and Latin', () => {
    const others = codes.filter((other) => other !== code).map((other) => SCRIPTS[other]);
    // The danda and the zero-width marks belong to several scripts and are not letters.
    expect(keys.filter((key) => others.some((script) => script.test(texts[key].replace(/[^\p{L}]/gu, ''))))).toEqual([]);
  });

  test('has the same values to fill in as the English text', () => {
    expect(keys.filter((key) => marks(texts[key]).join() !== marks(en[key]).join())).toEqual([]);
  });

  test('has digits 0-9 only', () => {
    expect(keys.filter((key) => /[^\P{Nd}0-9]/u.test(texts[key]))).toEqual([]);
  });
});

test('no screen has a text of its own', () => {
  // Data for the server or the hospital's staff, and texts of the server that are recognized.
  const allowed: Record<string, string[]> = {
    'patients/family.ts': ['Male', 'Female', 'Other'],
    'appointments/CancelDialog.tsx': ['Cancelled by the patient in the mobile app'],
    'app/(tabs)/appointments/reschedule/[id].tsx': ['Rescheduled by the patient in the mobile app'],
    'chat/chatError.ts': ['For this family member', 'Please wait'],
    // Sent to the server, and a line that only a development build shows.
    'api/client.ts': ['Authorization', 'Bearer '],
    'app/register.tsx': ['Bearer '],
    'patients/PatientContext.tsx': ['no response'],
    'storage/chatLanguage.ts': ['English', 'தமிழ்', 'हिन्दी', 'తెలుగు', 'മലയാളം', 'ಕನ್ನಡ', 'اردو'],
  };
  const files = (readdirSync(SRC, { recursive: true }) as string[])
    .map((file) => file.replace(/\\/g, '/'))
    .filter((file) => /\.tsx?$/.test(file) && !/__tests__|^testUtils\/|^i18n\/strings\.ts$/.test(file));
  expect(files.length).toBeGreaterThan(50);
  const found = files.flatMap((file) =>
    hardCodedTexts(file, readFileSync(join(SRC, file), 'utf8'), allowed[file]).map((text) => `${relative('.', file)}:${text}`),
  );
  expect(found).toEqual([]);
});

test('the search for hard-coded texts finds them', () => {
  const find = (code: string) => hardCodedTexts('x.tsx', code);
  for (const code of [
    '<Text>Sign in</Text>', '<Text>ok {n}</Text>', '<Button title="Send" />', '<Button title={busy ? "wait" : t("send")} />',
    '<Text>{`${n} years left`}</Text>', '<Text>{empty ? "None" : n}</Text>', 'Alert.alert("Not booked")',
    'const options = { title: "Home" }', '<Text>{"வணக்கம்"}</Text>',
  ]) {
    expect([code, find(code)]).toEqual([code, [expect.any(String)]]);
  }
  for (const code of [
    '<Text>{t("signIn")}</Text>', '<Icon name="arrow-back" />', 'throw new Error("must be used inside")', 'import x from "A b"',
    '<View>{__DEV__ && <Text>Build 1</Text>}</View>', 'const a: "Male" = b', 'const s = { color: "#FFF", flex: "row" }',
    '<Text>{`${a}, ${b}`} · ›</Text>',
  ]) {
    expect([code, find(code)]).toEqual([code, []]);
  }
});

test('TRANSLATION_REVIEW.md has the texts of the app', () => {
  if (process.env.UPDATE_TRANSLATIONS) writeFileSync(REVIEW, translationReview());
  expect(readFileSync(REVIEW, 'utf8').replace(/\r\n/g, '\n')).toBe(translationReview());
});

// ── dates, times and amounts ──

const t = (code: Parameters<typeof translate>[0]): Translate => (key, values) => translate(code, key, values);

test('dates and times are in the language, with digits 0-9', () => {
  expect(formatDate(t('en'), '2026-12-18')).toBe('Fri 18 Dec');
  expect(formatDate(t('en'), '2026-12-18', true)).toBe('Fri 18 Dec 2026');
  expect(formatDate(t('ta'), '2026-12-18', true)).toBe('வெள்., 18 டிச. 2026');
  expect(formatDate(t('hi'), '2026-12-18')).toBe('शुक्र, 18 दिस॰');
  expect(formatDate(t('te'), '2026-12-18', true)).toBe('18 డిసెం 2026, శుక్ర');
  expect(formatDate(t('ur'), '2026-12-18', true)).toBe('جمعہ، 18 دسمبر 2026');
  expect(formatDay(t('kn'), '2026-01-05')).toBe('5 ಜನ 2026');
  for (const wrong of ['', 'soon', '2026-13-01']) expect(formatDate(t('hi'), wrong)).toBe(wrong);

  const clock = (time: string) => formatClock(t('en'), time);
  expect(['00:05', '09:30', '12:00', '17:45:00'].map(clock)).toEqual(['12:05 am', '9:30 am', '12:00 pm', '5:45 pm']);
  expect(['', '25:00', 'noon'].map(clock)).toEqual(['', '25:00', 'noon']);
  expect(formatClock(t('ur'), '17:45')).toBe('\u20665:45 PM\u2069');
});

test('amounts have the rupee sign and Indian groups', () => {
  expect([0, 500, 1500, 150000.5, 12345678].map(formatAmount)).toEqual(['₹0', '₹500', '₹1,500', '₹1,50,000.50', '₹1,23,45,678']);
});

test('phone numbers keep their order in Urdu', () => {
  expect(numberText('+91 98765 43210', 'ur')).toBe('\u2066+91 98765 43210\u2069');
  expect(translate('ur', 'codeSentTo', { phone: '+91 98765' })).toContain('\u2066+91 98765\u2069');
  expect(numberText('+91 98765 43210', 'hi')).toBe('+91 98765 43210');
  for (const text of ['6', 'PT00001', '9 am - 5 pm']) expect(numberText(text, 'ur')).toBe(text);
});
