import * as SecureStore from 'expo-secure-store';

import type { ChatLanguage } from '../api/types';

const CHAT_LANGUAGE_KEY = 'chat_language';
/** The language the server has. When it differs from the one above, the choice still has to be sent. */
const SERVER_LANGUAGE_KEY = 'server_language';

export const LANGUAGE_NAMES: Record<ChatLanguage, string> = {
  en: 'English',
  ta: 'தமிழ்',
  hi: 'हिन्दी',
  te: 'తెలుగు',
  ml: 'മലയാളം',
  kn: 'ಕನ್ನಡ',
  ur: 'اردو',
};

export function isLanguage(value: unknown): value is ChatLanguage {
  return typeof value === 'string' && Object.hasOwn(LANGUAGE_NAMES, value);
}

/** The language the phone is set to, for the screens before signing in. English when the app does not have it. */
export function phoneLanguage(): ChatLanguage {
  const code = Intl.DateTimeFormat().resolvedOptions().locale.split('-')[0];
  return isLanguage(code) ? code : 'en';
}

// Failures are ignored: the app is then in English, or in the language of the account.

async function read(key: string): Promise<ChatLanguage | null> {
  const raw = await SecureStore.getItemAsync(key).catch(() => null);
  return isLanguage(raw) ? raw : null;
}

export const getChatLanguage = () => read(CHAT_LANGUAGE_KEY);
export const getServerLanguage = () => read(SERVER_LANGUAGE_KEY);

export async function saveChatLanguage(language: ChatLanguage): Promise<void> {
  await SecureStore.setItemAsync(CHAT_LANGUAGE_KEY, language).catch(() => {});
}

export async function saveServerLanguage(language: ChatLanguage): Promise<void> {
  await SecureStore.setItemAsync(SERVER_LANGUAGE_KEY, language).catch(() => {});
}

/** When signing out: the next account on this phone has its own language. */
export async function clearLanguage(): Promise<void> {
  await Promise.all(
    [CHAT_LANGUAGE_KEY, SERVER_LANGUAGE_KEY].map((key) => SecureStore.deleteItemAsync(key).catch(() => {})),
  );
}
