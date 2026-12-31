import type { TextKey } from '../i18n/strings';

export const DEFAULT_COUNTRY_CODE = '91';

export function onlyDigits(value: string): string {
  return value.replace(/\D/g, '');
}

/** Digits of the number without country code. Accepts pasted forms like +91 98765 43210 or 098765 43210. */
export function cleanNumber(value: string, countryCode: string): string {
  let digits = onlyDigits(value);
  if (countryCode !== DEFAULT_COUNTRY_CODE) return digits.slice(0, 14);
  if (digits.length === 12 && digits.startsWith('91')) digits = digits.slice(2);
  if (digits.length === 11 && digits.startsWith('0')) digits = digits.slice(1);
  return digits.slice(0, 10);
}

/** Returns the text to show when the number cannot be valid, else null. The server does the full check. */
export function phoneProblem(number: string, countryCode: string): TextKey | null {
  if (!countryCode) return 'enterCountryCode';
  if (countryCode === DEFAULT_COUNTRY_CODE) {
    return /^[6-9]\d{9}$/.test(number) ? null : 'enterTenDigits';
  }
  return number.length >= 6 ? null : 'enterValidNumber';
}
