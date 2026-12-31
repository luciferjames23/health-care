import { Stack } from 'expo-router';

import { useAccount } from '../../../account/AccountContext';
import { BackToHome } from '../../../components/BackToHome';
import { headerOptions, palette } from '../../../ui';

// So that a screen opened through a link has the Help screen below it.
export const unstable_settings = { anchor: 'index' };

export default function HelpLayout() {
  const { t } = useAccount();
  return (
    <Stack screenOptions={{ ...headerOptions, contentStyle: { backgroundColor: palette.background } }}>
      <Stack.Screen name="index" options={{ title: t('help'), headerLeft: () => <BackToHome /> }} />
      <Stack.Screen name="callback" options={{ title: t('requestCallback') }} />
    </Stack>
  );
}
