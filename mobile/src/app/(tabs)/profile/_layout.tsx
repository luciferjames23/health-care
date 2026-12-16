import Ionicons from '@expo/vector-icons/Ionicons';
import { Stack, useRouter } from 'expo-router';
import { Pressable } from 'react-native';

import { useAccount } from '../../../account/AccountContext';
import { colors } from '../../../components/ui';

// So that a screen opened through a link has the profile below it.
export const unstable_settings = { anchor: 'index' };

/** The profile is the first screen of its stack, so there is no back button of its own. */
function BackToHome() {
  const router = useRouter();
  const { t } = useAccount();
  return (
    <Pressable
      accessibilityRole="button"
      accessibilityLabel={t('backToHome')}
      hitSlop={12}
      onPress={() => router.navigate('/')}
      style={{ marginEnd: 16 }}
    >
      <Ionicons name="arrow-back" color={colors.text} size={24} />
    </Pressable>
  );
}

export default function ProfileLayout() {
  const { t } = useAccount();
  return (
    <Stack screenOptions={{ contentStyle: { backgroundColor: colors.background } }}>
      <Stack.Screen name="index" options={{ title: t('profile'), headerLeft: () => <BackToHome /> }} />
      <Stack.Screen name="add" options={{ title: t('addFamilyMember') }} />
      <Stack.Screen name="edit/[id]" options={{ title: t('editFamilyMember') }} />
    </Stack>
  );
}
