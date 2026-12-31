import Ionicons from '@expo/vector-icons/Ionicons';
import { useRouter } from 'expo-router';
import { Pressable } from 'react-native';

import { useRtl, useTranslate } from '../i18n/LanguageContext';
import { colors } from './ui';

/** For the first screen of a stack that is opened from the Home header: it has no back button of its own. */
export function BackToHome() {
  const router = useRouter();
  const t = useTranslate();
  const rtl = useRtl();
  return (
    <Pressable
      accessibilityRole="button"
      accessibilityLabel={t('backToHome')}
      hitSlop={12}
      onPress={() => router.navigate('/')}
      style={{ marginEnd: 16 }}
    >
      <Ionicons name={rtl ? 'arrow-forward' : 'arrow-back'} color={colors.text} size={24} />
    </Pressable>
  );
}
