import { useRootNavigationState, useRouter } from 'expo-router';
import { useEffect, useRef, useState } from 'react';

import { useAccount } from '../account/AccountContext';
import { ConfirmDialog } from '../components/ConfirmDialog';
import {
  askPermission,
  bookingIdOf,
  notifications,
  onTokenChange,
  permission,
  promptAnswer,
  registerPush,
  savePromptAnswer,
} from './push';

/**
 * After signing in: registers the push token, or first explains why the app asks for permission. Asks only once;
 * after "Not now" or a "no" on the phone's own question only the switch in Profile turns notifications on.
 */
export function PushSetup() {
  const { t, notificationsEnabled } = useAccount();
  const [intro, setIntro] = useState(false);
  const [busy, setBusy] = useState(false);
  const decided = useRef(false);

  useEffect(() => {
    if (notificationsEnabled !== true || !notifications()) return;
    let active = true;
    void (async () => {
      const allowed = await permission();
      if (!active) return;
      if (allowed === 'granted') {
        void registerPush();
      } else if (allowed === 'undetermined' && !decided.current && !(await promptAnswer()) && active) {
        decided.current = true;
        setIntro(true);
      }
    })();
    const stop = onTokenChange(() => void registerPush());
    return () => {
      active = false;
      stop();
    };
  }, [notificationsEnabled]);

  if (!intro) return null;
  const answer = async (yes: boolean) => {
    setBusy(true);
    const granted = yes && (await askPermission());
    await savePromptAnswer(granted ? 'accepted' : 'declined');
    if (granted) await registerPush();
    setBusy(false);
    setIntro(false);
  };
  return (
    <ConfirmDialog
      title={t('notificationsIntroTitle')}
      text={t('notificationsIntroText')}
      confirmTitle={t('turnOn')}
      cancelTitle={t('notNow')}
      busy={busy}
      onConfirm={() => void answer(true)}
      onClose={() => void answer(false)}
    />
  );
}

/** Rendered only where expo-notifications is loaded. */
function OpenTappedNotification() {
  const module = notifications()!;
  const response = module.useLastNotificationResponse();
  const navigationReady = !!useRootNavigationState()?.key;
  const router = useRouter();
  const handled = useRef<string | null>(null);

  useEffect(() => {
    if (!response || !navigationReady || response.actionIdentifier !== module.DEFAULT_ACTION_IDENTIFIER) return;
    const { identifier, content } = response.notification.request;
    if (handled.current === identifier) return;
    handled.current = identifier;
    // So that it does not open again after signing out and in.
    module.clearLastNotificationResponse();
    const bookingId = bookingIdOf(content.data);
    if (bookingId) router.navigate({ pathname: '/appointments/[id]', params: { id: bookingId } });
    else router.navigate('/appointments');
  }, [response, navigationReady, module, router]);
  return null;
}

/**
 * Opens My Appointments, or the booking, for a tapped notification: also when the tap started the app. Mounted
 * with the signed-in screens, so it waits for the start and for signing in.
 */
export function NotificationOpener() {
  return notifications() ? <OpenTappedNotification /> : null;
}
