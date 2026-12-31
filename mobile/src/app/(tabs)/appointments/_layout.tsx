import { Stack } from 'expo-router';

import { PatientSwitcher } from '../../../components/PatientSwitcher';
import { useTranslate } from '../../../i18n/LanguageContext';
import { headerOptions, palette } from '../../../ui';

// So that a screen opened from another tab has the first screen below it.
export const unstable_settings = { anchor: 'index' };

export default function AppointmentsLayout() {
  const t = useTranslate();
  return (
    <Stack screenOptions={{ ...headerOptions, contentStyle: { backgroundColor: palette.background } }}>
      {/* Only the list depends on the chosen patient; the other screens show one appointment. */}
      <Stack.Screen name="index" options={{ title: t('myAppointments'), headerRight: () => <PatientSwitcher /> }} />
      <Stack.Screen name="[id]" options={{ title: t('appointment') }} />
      <Stack.Screen name="reschedule/[id]" options={{ title: t('reschedule') }} />
    </Stack>
  );
}
