import { Stack } from 'expo-router';

import { useAccount } from '../../../account/AccountContext';
import { BackToHome } from '../../../components/BackToHome';
import { colors } from '../../../components/ui';

// So that a screen opened through a link has the profile below it.
export const unstable_settings = { anchor: 'index' };

export default function ProfileLayout() {
  const { t } = useAccount();
  return (
    <Stack screenOptions={{ contentStyle: { backgroundColor: colors.background } }}>
      <Stack.Screen name="index" options={{ title: t('profile'), headerLeft: () => <BackToHome /> }} />
      <Stack.Screen name="add" options={{ title: t('addFamilyMember') }} />
      <Stack.Screen name="edit/[id]" options={{ title: t('editDetails') }} />
    </Stack>
  );
}
