import { isRunningInExpoGo } from 'expo';
import Constants from 'expo-constants';
import * as Device from 'expo-device';
import * as SecureStore from 'expo-secure-store';
import { Platform } from 'react-native';

import { api } from '../api/client';
import { translateNow } from '../i18n/LanguageContext';
import { getDeviceId } from '../storage/deviceId';

type NotificationsModule = typeof import('expo-notifications');

/** The Android channel the server sends to (push_notifications.ANDROID_CHANNEL). */
export const CHANNEL_ID = 'appointments';

const TOKEN_KEY = 'push_token';
const PROMPT_KEY = 'push_prompt';

/**
 * Push works in an installed build on a real phone only. Expo Go on Android throws as soon as a push token is
 * asked for, so expo-notifications is not even loaded there.
 */
export function pushSupported(): boolean {
  if (Platform.OS !== 'android' && Platform.OS !== 'ios') return false;
  if (isRunningInExpoGo()) return false;
  return Device.isDevice;
}

let loaded: NotificationsModule | null | undefined;

/** expo-notifications, or null where push is not supported. */
export function notifications(): NotificationsModule | null {
  if (loaded !== undefined) return loaded;
  loaded = null;
  if (!pushSupported()) return loaded;
  try {
    // eslint-disable-next-line @typescript-eslint/no-require-imports
    const module: NotificationsModule = require('expo-notifications');
    // Also shown while the app is open.
    module.setNotificationHandler({
      handleNotification: async () => ({
        shouldShowBanner: true,
        shouldShowList: true,
        shouldPlaySound: true,
        shouldSetBadge: false,
      }),
    });
    loaded = module;
  } catch {
    loaded = null;
  }
  return loaded;
}

/** Android 13 and later only asks for permission once a channel exists. */
async function createChannel(module: NotificationsModule): Promise<void> {
  if (Platform.OS !== 'android') return;
  await module.setNotificationChannelAsync(CHANNEL_ID, {
    name: translateNow('channelName'),
    description: translateNow('channelDescription'),
    importance: module.AndroidImportance.HIGH,
  });
}

export type Permission = 'granted' | 'denied' | 'undetermined' | 'unsupported';

export async function permission(): Promise<Permission> {
  const module = notifications();
  if (!module) return 'unsupported';
  try {
    const { status } = await module.getPermissionsAsync();
    return status === 'granted' ? 'granted' : status === 'denied' ? 'denied' : 'undetermined';
  } catch {
    return 'unsupported';
  }
}

/** Shows the phone's own permission question. True when notifications are allowed. */
export async function askPermission(): Promise<boolean> {
  const module = notifications();
  if (!module) return false;
  try {
    await createChannel(module);
    const { status } = await module.requestPermissionsAsync();
    return status === 'granted';
  } catch {
    return false;
  }
}

/** 'declined': the patient said no to the explanation or to the phone's question. They are not asked again. */
export async function promptAnswer(): Promise<'accepted' | 'declined' | null> {
  const value = await SecureStore.getItemAsync(PROMPT_KEY).catch(() => null);
  return value === 'accepted' || value === 'declined' ? value : null;
}

export async function savePromptAnswer(answer: 'accepted' | 'declined'): Promise<void> {
  await SecureStore.setItemAsync(PROMPT_KEY, answer).catch(() => {});
}

function projectId(): string | undefined {
  return Constants.expoConfig?.extra?.eas?.projectId ?? Constants.easConfig?.projectId;
}

async function removeFromServer(token: string): Promise<void> {
  // The path must keep the [ and ] of an Expo token.
  await api.delete(`/devices/${encodeURIComponent(token)}`, { timeout: 5000 });
}

let registering: Promise<boolean> | null = null;

/**
 * Sends this phone's push token to the server, when notifications are allowed. Again after the token changed,
 * and then the old one is removed. True when the server has the token. Never rejects.
 */
export function registerPush(): Promise<boolean> {
  registering ??= doRegister().finally(() => {
    registering = null;
  });
  return registering;
}

async function doRegister(): Promise<boolean> {
  const module = notifications();
  if (!module || (await permission()) !== 'granted') return false;
  try {
    await createChannel(module);
    const { data: token } = await module.getExpoPushTokenAsync({ projectId: projectId() });
    const platform = Platform.OS === 'ios' ? 'ios' : 'android';
    await api.post('/devices', { token, platform, device_id: await getDeviceId() });
    const previous = await SecureStore.getItemAsync(TOKEN_KEY).catch(() => null);
    await SecureStore.setItemAsync(TOKEN_KEY, token);
    if (previous && previous !== token) await removeFromServer(previous).catch(() => {});
    return true;
  } catch {
    return false; // tried again at the next start or token change
  }
}

/** Removes this phone's token from the server, for signing out or switching notifications off. Never rejects. */
export async function unregisterPush(): Promise<void> {
  await registering?.catch(() => {});
  const token = await SecureStore.getItemAsync(TOKEN_KEY).catch(() => null);
  if (!token) return;
  try {
    await removeFromServer(token);
  } catch {
    // Offline: the server removes the token when the push service reports it, or another account takes it over.
  }
  await SecureStore.deleteItemAsync(TOKEN_KEY).catch(() => {});
}

/** Calls `onChange` when the phone gets a new push token. Returns the unsubscribe function. */
export function onTokenChange(onChange: () => void): () => void {
  const module = notifications();
  if (!module) return () => {};
  const subscription = module.addPushTokenListener(onChange);
  return () => subscription.remove();
}

const BOOKING_ID = /^[A-Za-z0-9_-]{1,50}$/;

/** The booking to open for a tapped notification, or null for the list. Only type and booking_id are sent. */
export function bookingIdOf(data: unknown): string | null {
  const value = (data as { booking_id?: unknown } | null)?.booking_id;
  return typeof value === 'string' && BOOKING_ID.test(value) ? value : null;
}
