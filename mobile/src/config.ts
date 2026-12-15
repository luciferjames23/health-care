const API_PREFIX = '/api/mobile/v1';

// Expo only inlines EXPO_PUBLIC_* variables that are written out in full like this.
const raw = (process.env.EXPO_PUBLIC_API_BASE_URL ?? '').trim().replace(/\/+$/, '');

/** Empty when EXPO_PUBLIC_API_BASE_URL is not set. */
export const API_BASE_URL = !raw || raw.endsWith(API_PREFIX) ? raw : raw + API_PREFIX;
