import { Stack } from 'expo-router';

import { PatientSwitcher } from '../../../components/PatientSwitcher';
import { colors } from '../../../components/ui';
import { useTranslate } from '../../../i18n/LanguageContext';

// So that a screen opened from another tab has the first screen below it.
export const unstable_settings = { anchor: 'index' };

export default function AppointmentsLayout() {
  const t = useTranslate();
  return (
    <Stack screenOptions={{ contentStyle: { backgroundColor: colors.background } }}>
      {/* Only the list depends on the chosen patient; the other screens show one appointment. */}
      <Stack.Screen name="index" options={{ title: t('myAppointments'), headerRight: () => <PatientSwitcher /> }} />
      <Stack.Screen name="[id]" options={{ title: t('appointment') }} />
      <Stack.Screen name="reschedule/[id]" options={{ title: t('reschedule') }} />
    </Stack>
  );
}
