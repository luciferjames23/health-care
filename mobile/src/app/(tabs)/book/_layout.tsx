import { Stack } from 'expo-router';

import { PatientSwitcher } from '../../../components/PatientSwitcher';
import { colors } from '../../../components/ui';

// So that a screen opened from another tab has the first screen below it.
export const unstable_settings = { anchor: 'index' };

export default function BookLayout() {
  return (
    <Stack
      screenOptions={{ headerRight: () => <PatientSwitcher />, contentStyle: { backgroundColor: colors.background } }}
    >
      <Stack.Screen name="index" options={{ title: 'Book' }} />
      <Stack.Screen name="doctors" options={{ title: 'Doctors' }} />
      <Stack.Screen name="doctor/[id]" options={{ title: 'Date and time' }} />
      <Stack.Screen name="confirm" options={{ title: 'Confirm' }} />
      <Stack.Screen name="success" options={{ title: 'Booked', headerBackVisible: false }} />
    </Stack>
  );
}
