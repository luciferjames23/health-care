import * as SecureStore from 'expo-secure-store';

export interface StoredTokens {
  access_token: string;
  refresh_token: string;
}

// One key for both, so a rotated pair is always saved together.
const TOKENS_KEY = 'auth_tokens';

export async function getTokens(): Promise<StoredTokens | null> {
  try {
    const raw = await SecureStore.getItemAsync(TOKENS_KEY);
    return raw ? (JSON.parse(raw) as StoredTokens) : null;
  } catch {
    // Unreadable, e.g. after a device restore: the user has to sign in again.
    return null;
  }
}

export async function saveTokens({ access_token, refresh_token }: StoredTokens): Promise<void> {
  await SecureStore.setItemAsync(TOKENS_KEY, JSON.stringify({ access_token, refresh_token }));
}

/** Never rejects, so the user always reaches the sign-in screen. */
export async function clearTokens(): Promise<void> {
  await SecureStore.deleteItemAsync(TOKENS_KEY).catch(() => {});
}
