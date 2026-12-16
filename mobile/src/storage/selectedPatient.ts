import * as SecureStore from 'expo-secure-store';

const SELECTED_PATIENT_KEY = 'selected_patient_id';

// Failures are ignored: the app then starts with the account's own patient.

export async function getSelectedPatientId(): Promise<number | null> {
  const raw = await SecureStore.getItemAsync(SELECTED_PATIENT_KEY).catch(() => null);
  return Number(raw) || null;
}

export async function saveSelectedPatientId(id: number): Promise<void> {
  await SecureStore.setItemAsync(SELECTED_PATIENT_KEY, String(id)).catch(() => {});
}

export async function clearSelectedPatientId(): Promise<void> {
  await SecureStore.deleteItemAsync(SELECTED_PATIENT_KEY).catch(() => {});
}
