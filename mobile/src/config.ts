const API_PREFIX = '/api/mobile/v1';

// Expo only inlines EXPO_PUBLIC_* variables that are written out in full like this.
const raw = (process.env.EXPO_PUBLIC_API_BASE_URL ?? '')
  .replace(/^[\s"']+|[\s"']+$/g, '')
  .replace(/\/+$/, '');

/** Empty when EXPO_PUBLIC_API_BASE_URL is not set. */
export const API_BASE_URL = !raw || raw.endsWith(API_PREFIX) ? raw : raw + API_PREFIX;

/** Shown in development only, to tell which version a phone has loaded. Change it with each test round. */
export const DEV_BUILD = '12';

/** For the sign-in screen in development: what is wrong with the URL, else only its host name. */
export const API_URL_STATUS = describeUrl(raw);

function describeUrl(url: string): string {
  if (!url) return 'missing';
  if (!url.startsWith('https://')) return 'must start with https://';
  return url.slice('https://'.length).split(/[/?#]/)[0].split('@').pop() ?? '';
}
