import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { AppState } from 'react-native';

import { api } from '../api/client';
import type { AppError } from '../api/errors';
import type { Account, ChatLanguage } from '../api/types';
import { useSingleRequest } from '../auth/useSingleRequest';
import { translate, type Translate } from '../i18n/strings';
import {
  getChatLanguage,
  getServerLanguage,
  isLanguage,
  phoneLanguage,
  saveChatLanguage,
  saveServerLanguage,
} from '../storage/chatLanguage';

interface AccountState {
  /** Of the app and the chat. */
  language: ChatLanguage;
  setLanguage: (language: ChatLanguage) => void;
  /** False while the choice is only on this phone. */
  languageSaved: boolean;
  t: Translate;
  phoneLast4: string | null;
  /** Null until it is known. */
  canEditSelf: boolean | null;
  /** Appointment push notifications, on the server. Null until it is known. */
  notificationsEnabled: boolean | null;
  /** Saves the setting on the server. Rejects when it could not be saved. */
  saveNotifications: (enabled: boolean) => Promise<void>;
  busy: boolean;
  error: AppError | null;
  /** Never rejects: failures end up in `error`. */
  reload: () => Promise<unknown>;
}

const AccountContext = createContext<AccountState | null>(null);

/**
 * The settings of the signed-in account. The language is kept on the phone and on the server. A choice that
 * could not be sent wins over the server's language and is sent later; otherwise the server's language wins.
 */
export function AccountProvider({ children }: { children: ReactNode }) {
  const { busy, error, run } = useSingleRequest();
  const [language, setShown] = useState<ChatLanguage>('en');
  const [languageSaved, setLanguageSaved] = useState(true);
  const [phoneLast4, setPhoneLast4] = useState<string | null>(null);
  const [canEditSelf, setCanEditSelf] = useState<boolean | null>(null);
  const [notificationsEnabled, setNotificationsEnabled] = useState<boolean | null>(null);

  const open = useRef(true); // false after signing out
  const stored = useRef<Promise<void> | null>(null);
  /** The choice that still has to be sent. */
  const unsent = useRef<ChatLanguage | null>(null);

  const readStored = useCallback(async () => {
    const [chosen, onServer] = await Promise.all([getChatLanguage(), getServerLanguage()]);
    // A choice made before the stored one was read wins.
    if (!chosen || unsent.current || !open.current) return;
    setShown(chosen);
    if (chosen === onServer) return;
    unsent.current = chosen;
    setLanguageSaved(false);
  }, []);

  const reload = useCallback(
    () =>
      run(async () => {
        await (stored.current ??= readStored());
        for (;;) {
          const sent = unsent.current;
          const { data } = await (sent
            ? api.put<Account>('/account', { language: sent })
            : api.get<Account>('/account'));
          if (!open.current) return;
          setPhoneLast4(data.phone_last4);
          setCanEditSelf(!!data.can_edit_self);
          setNotificationsEnabled(data.notifications_enabled !== false);
          if (unsent.current !== sent) continue; // another language was chosen meanwhile: send that one too
          if (!isLanguage(data.language)) return;
          unsent.current = null;
          setShown(data.language);
          setLanguageSaved(true);
          await Promise.all([saveChatLanguage(data.language), saveServerLanguage(data.language)]);
          if (!unsent.current) return;
        }
      }),
    [run, readStored],
  );

  useEffect(() => {
    open.current = true;
    void reload();
    return () => {
      open.current = false;
    };
  }, [reload]);

  // The connection is often back when the user returns to the app.
  const incomplete = !!error;
  useEffect(() => {
    if (!incomplete) return;
    const subscription = AppState.addEventListener('change', (state) => {
      if (state === 'active') void reload();
    });
    return () => subscription.remove();
  }, [incomplete, reload]);

  const setLanguage = useCallback(
    (next: ChatLanguage) => {
      unsent.current = next;
      setShown(next);
      setLanguageSaved(false);
      void saveChatLanguage(next);
      void reload(); // ignored while a request is running, which then sends this choice itself
    },
    [reload],
  );

  const saveNotifications = useCallback(async (enabled: boolean) => {
    const { data } = await api.put<Account>('/account', { notifications_enabled: enabled });
    if (open.current) setNotificationsEnabled(data.notifications_enabled !== false);
  }, []);

  const t = useCallback<Translate>((key, values) => translate(language, key, values), [language]);

  const value = useMemo(
    () => ({
      language, setLanguage, languageSaved, t, phoneLast4, canEditSelf, notificationsEnabled, saveNotifications, busy,
      error, reload,
    }),
    [
      language, setLanguage, languageSaved, t, phoneLast4, canEditSelf, notificationsEnabled, saveNotifications, busy,
      error, reload,
    ],
  );
  return <AccountContext.Provider value={value}>{children}</AccountContext.Provider>;
}

const translateForPhone: Translate = (key, values) => translate(phoneLanguage(), key, values);

/** Also for the screens before signing in, which use the language of the phone. */
export function useTranslate(): Translate {
  return useContext(AccountContext)?.t ?? translateForPhone;
}

export function useAccount(): AccountState {
  const value = useContext(AccountContext);
  if (!value) throw new Error('useAccount must be used inside AccountProvider');
  return value;
}
