import * as SecureStore from 'expo-secure-store';

import type { ChatLanguage } from '../api/types';

const CHAT_LANGUAGE_KEY = 'chat_language';

export const LANGUAGE_NAMES: Record<ChatLanguage, string> = {
  en: 'English',
  ta: 'தமிழ்',
  hi: 'हिन्दी',
  te: 'తెలుగు',
  ml: 'മലയാളം',
  kn: 'ಕನ್ನಡ',
  ur: 'اردو',
};

// Failures are ignored: the chat is then in English.

export async function getChatLanguage(): Promise<ChatLanguage | null> {
  const raw = await SecureStore.getItemAsync(CHAT_LANGUAGE_KEY).catch(() => null);
  return raw && Object.hasOwn(LANGUAGE_NAMES, raw) ? (raw as ChatLanguage) : null;
}

export async function saveChatLanguage(language: ChatLanguage): Promise<void> {
  await SecureStore.setItemAsync(CHAT_LANGUAGE_KEY, language).catch(() => {});
}
