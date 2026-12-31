import { Stack } from 'expo-router';

import { PatientSwitcher } from '../../../components/PatientSwitcher';
import { colors } from '../../../components/ui';
import { useTranslate } from '../../../i18n/LanguageContext';

// So that a screen opened from another tab has the first screen below it.
export const unstable_settings = { anchor: 'index' };

export default function BookLayout() {
  const t = useTranslate();
  return (
    <Stack
      screenOptions={{ headerRight: () => <PatientSwitcher />, contentStyle: { backgroundColor: colors.background } }}
    >
      <Stack.Screen name="index" options={{ title: t('book') }} />
      <Stack.Screen name="doctors" options={{ title: t('doctors') }} />
      <Stack.Screen name="doctor/[id]" options={{ title: t('dateAndTime') }} />
      <Stack.Screen name="confirm" options={{ title: t('confirm') }} />
      <Stack.Screen name="success" options={{ title: t('booked'), headerBackVisible: false }} />
    </Stack>
  );
}
