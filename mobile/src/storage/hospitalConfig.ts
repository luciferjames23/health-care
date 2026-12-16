import * as SecureStore from 'expo-secure-store';

import type { HospitalConfig } from '../api/types';

// The emergency number has its own entry: the rest can be too long for some phones to store.
const EMERGENCY_KEY = 'hospital_emergency_phone';
const CONFIG_KEY = 'hospital_config';

// Failures are ignored: the app then loads the details again, and the emergency number is 112.
// Not deleted when signing out: these are public details of the hospital, not of the account.

export async function getSavedHospital(): Promise<{ emergencyPhone: string | null; config: HospitalConfig | null }> {
  const [emergencyPhone, raw] = await Promise.all(
    [EMERGENCY_KEY, CONFIG_KEY].map((key) => SecureStore.getItemAsync(key).catch(() => null)),
  );
  try {
    return { emergencyPhone, config: raw ? (JSON.parse(raw) as HospitalConfig) : null };
  } catch {
    return { emergencyPhone, config: null };
  }
}

export async function saveHospital(config: HospitalConfig): Promise<void> {
  await Promise.all([
    SecureStore.setItemAsync(EMERGENCY_KEY, config.emergency_phone ?? '').catch(() => {}),
    SecureStore.setItemAsync(CONFIG_KEY, JSON.stringify(config)).catch(() => {}),
  ]);
}
