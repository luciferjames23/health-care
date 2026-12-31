import { en, translations, type TextKey } from '../i18n/strings';
import { LANGUAGE_NAMES } from '../storage/chatLanguage';

const NAMES = { ta: 'Tamil', hi: 'Hindi', te: 'Telugu', ml: 'Malayalam', kn: 'Kannada', ur: 'Urdu' } as const;
// The marks that keep a time in order inside Urdu text are not visible, so they are written out.
const cell = (text: string) =>
  text.replace(/\|/g, '\\|').replace(/[\u2066\u2069]/g, (mark) => (mark === '\u2066' ? '⟦' : '⟧'));

/** The content of TRANSLATION_REVIEW.md. */
export function translationReview(): string {
  const keys = Object.keys(en) as TextKey[];
  const codes = Object.keys(NAMES) as (keyof typeof NAMES)[];
  return [
    '# Translations of the mobile app, to review',
    '',
    'Please check these translations as a native speaker. They were not checked by one yet.',
    '',
    '- Correct the text in the last column, or send the key with your correction. The key itself stays as it is.',
    '- Keep every part in braces, such as `{count}`: the app fills in a value there. You may move it in the sentence.',
    '- Buttons and tabs need short texts. A button gives an order ("Save"), as polite as the rest of the app.',
    '- Names, patient IDs, phone numbers and amounts are not translated. Digits are always 0-9.',
    '- In Urdu, `⟦` and `⟧` stand for marks that are not visible. Please leave them where they are.',
    '- The answers of the chat assistant come from the server and are not in this list.',
    '',
    'For developers: this file is made from `src/i18n/strings.ts`. Put corrections there, then run',
    '`npm run translations`. A test fails when the two are different.',
    '',
    ...codes.flatMap((code) => [
      `## ${NAMES[code]} (${LANGUAGE_NAMES[code]})`,
      '',
      '| Key | English | Translation |',
      '| --- | --- | --- |',
      ...keys.map((key) => `| ${key} | ${cell(en[key])} | ${cell(translations[code][key])} |`),
      '',
    ]),
  ].join('\n');
}
