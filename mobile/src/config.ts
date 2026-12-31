import Constants from 'expo-constants';

const API_PREFIX = '/api/mobile/v1';

// Expo only inlines EXPO_PUBLIC_* variables that are written out in full like this.
// Fall back to app.config.js extra.apiBaseUrl in case dev runtime env is unavailable.
const manifestApiUrl =
  typeof Constants.expoConfig?.extra?.apiBaseUrl === 'string'
    ? Constants.expoConfig.extra.apiBaseUrl
    : '';
const raw = (process.env.EXPO_PUBLIC_API_BASE_URL || manifestApiUrl)
  .replace(/^[\s"']+|[\s"']+$/g, '')
  .replace(/\/+$/, '');

/** Why the app cannot call the server, or null when the URL is usable. Only HTTPS is accepted. */
export const API_URL_PROBLEM: 'missing' | 'not-https' | null = !raw
  ? 'missing'
  : /^https:\/\/[^/?#\s]/i.test(raw)
    ? null
    : 'not-https';

/** Empty when EXPO_PUBLIC_API_BASE_URL is missing or is not an https:// address, so nothing is ever sent to it. */
export const API_BASE_URL = API_URL_PROBLEM ? '' : raw.endsWith(API_PREFIX) ? raw : raw + API_PREFIX;

/** Shown in development only, to tell which version a phone has loaded. Change it with each test round. */
export const DEV_BUILD = '19';

/** For the sign-in screen in development: what is wrong with the URL, else only its host name. */
export const API_URL_STATUS = API_URL_PROBLEM ?? raw.slice('https://'.length).split(/[/?#]/)[0].split('@').pop() ?? '';
