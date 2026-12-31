import { Stack } from 'expo-router';

import { PatientSwitcher } from '../../../components/PatientSwitcher';
import { useTranslate } from '../../../i18n/LanguageContext';
import { headerOptions, palette } from '../../../ui';

// So that a screen opened from another tab has the first screen below it.
export const unstable_settings = { anchor: 'index' };

export default function BookLayout() {
  const t = useTranslate();
  return (
    <Stack
      screenOptions={{
        ...headerOptions,
        headerRight: () => <PatientSwitcher />,
        contentStyle: { backgroundColor: palette.background },
      }}
    >
      <Stack.Screen name="index" options={{ title: t('book') }} />
      <Stack.Screen name="doctors" options={{ title: t('doctors') }} />
      <Stack.Screen name="doctor/[id]" options={{ title: t('dateAndTime') }} />
      <Stack.Screen name="confirm" options={{ title: t('confirm') }} />
      <Stack.Screen name="success" options={{ title: t('booked'), headerBackVisible: false }} />
    </Stack>
  );
}
