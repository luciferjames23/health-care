import Ionicons from '@expo/vector-icons/Ionicons';
import { StyleSheet, Text, View } from 'react-native';

import { useTranslate } from '../i18n/LanguageContext';
import { Button } from './Button';
import { radius, space, tones, type } from './theme';

interface ErrorBannerProps {
  text: string;
  /** Without it there is no "Try again". */
  onRetry?: () => void;
  retrying?: boolean;
}

export function ErrorBanner({ text, onRetry, retrying = false }: ErrorBannerProps) {
  const t = useTranslate();
  return (
    <View style={styles.banner}>
      <View style={styles.message}>
        <Ionicons name="alert-circle-outline" color={tones.danger.color} size={24} />
        <Text accessibilityLiveRegion="polite" style={styles.text}>
          {text}
        </Text>
      </View>
      {onRetry && <Button title={t('tryAgain')} onPress={onRetry} loading={retrying} variant="secondary" icon="refresh" />}
    </View>
  );
}

const styles = StyleSheet.create({
  banner: { gap: space.m, padding: space.l, borderRadius: radius.m, backgroundColor: tones.danger.background },
  message: { flexDirection: 'row', alignItems: 'center', gap: space.s },
  text: { ...type.body, flex: 1, color: tones.danger.color },
});
