import { Alert, Linking } from 'react-native';

import type { Translate } from '../i18n/strings';

/** India's national emergency number, for when the hospital's own is not known. */
export const NATIONAL_EMERGENCY = '112';

/** The text without spaces around it, or null when there is nothing to show. */
export function filled(value: unknown): string | null {
  return (typeof value === 'string' && value.trim()) || null;
}

/** Null for anything that cannot be dialled. */
export function phoneNumber(value: unknown): string | null {
  const number = filled(value);
  return number && /^\+?[\d ()-]+$/.test(number) && number.replace(/\D/g, '').length >= 3 ? number : null;
}

/** Opens the phone's dialler with the number. The user places the call there. */
export async function openDialler(number: string, t: Translate): Promise<void> {
  try {
    await Linking.openURL(`tel:${number.replace(/[^\d+]/g, '')}`);
  } catch {
    Alert.alert(t('cannotCall', { number }));
  }
}

export async function openMap(url: string, t: Translate): Promise<void> {
  try {
    if (!url.startsWith('https://')) throw new Error('not a web link');
    await Linking.openURL(url);
  } catch {
    Alert.alert(t('cannotOpenMap'));
  }
}
