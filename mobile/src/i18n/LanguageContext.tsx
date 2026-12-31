import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from 'react';
import { StyleSheet, View } from 'react-native';
import { LocaleDirContext } from 'expo-router/react-navigation';

import type { ChatLanguage } from '../api/types';
import { getChatLanguage, getLastLanguage, phoneLanguage } from '../storage/chatLanguage';
import { isRtl, translate, type Translate } from './strings';

interface LanguageState {
  /** Of every screen and the chat. */
  language: ChatLanguage;
  t: Translate;
  /** Only changes what is shown. A choice of the patient goes through setLanguage of useAccount. */
  showLanguage: (language: ChatLanguage) => void;
}

const LanguageContext = createContext<LanguageState | null>(null);

let shown: ChatLanguage | null = null;

/** For code outside components, such as the name of the notification channel. */
export const translateNow: Translate = (key, values) => translate(shown ?? phoneLanguage(), key, values);

/**
 * The language of the app, also on the screens before signing in: the last one that was chosen on this phone,
 * else the language of the phone. Shows nothing until it is known, so that no screen changes its language.
 */
export function LanguageProvider({ children }: { children: ReactNode }) {
  const [language, setLanguage] = useState<ChatLanguage | null>(null);

  const showLanguage = useCallback((next: ChatLanguage) => {
    shown = next;
    setLanguage(next);
  }, []);

  useEffect(() => {
    let open = true;
    void Promise.all([getChatLanguage(), getLastLanguage()]).then(([chosen, last]) => {
      if (open) showLanguage(chosen ?? last ?? phoneLanguage());
    });
    return () => {
      open = false;
    };
  }, [showLanguage]);

  const value = useMemo(
    () => language && { language, showLanguage, t: ((key, values) => translate(language, key, values)) as Translate },
    [language, showLanguage],
  );
  return value && <LanguageContext.Provider value={value}>{children}</LanguageContext.Provider>;
}

// Always the same function: effects depend on it.
const ignore = () => {};

export function useLanguage(): LanguageState {
  const value = useContext(LanguageContext);
  return value ?? { language: phoneLanguage(), t: translateNow, showLanguage: ignore };
}

export function useTranslate(): Translate {
  return useLanguage().t;
}

export function useRtl(): boolean {
  return isRtl(useLanguage().language);
}

/**
 * Turns everything inside around for right-to-left languages, headers included. A style and not
 * I18nManager.forceRTL: that one needs a restart, and stays on when the language changes.
 */
export function Direction({ children }: { children: ReactNode }) {
  const direction = useRtl() ? 'rtl' : 'ltr';
  return (
    <LocaleDirContext.Provider value={direction}>
      <View testID="direction" style={[styles.screen, { direction }]}>
        {children}
      </View>
    </LocaleDirContext.Provider>
  );
}

const styles = StyleSheet.create({ screen: { flex: 1 } });
