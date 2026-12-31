import type { ReactNode } from 'react';
import { StyleSheet, Text, View } from 'react-native';
import { useSafeAreaInsets } from 'react-native-safe-area-context';

import { useRtl, useTranslate } from '../i18n/LanguageContext';
import { IconButton } from './IconButton';
import { palette, space, TOUCH, type } from './theme';

interface ScreenHeaderProps {
  title: string;
  subtitle?: string;
  /** Without it there is no back button. */
  onBack?: () => void;
  /** In front of the title, such as an avatar or a logo. */
  leading?: ReactNode;
  /** Buttons at the end. */
  children?: ReactNode;
}

/** For screens that draw their own header, below the phone's status bar. */
export function ScreenHeader({ title, subtitle, onBack, leading, children }: ScreenHeaderProps) {
  const t = useTranslate();
  const rtl = useRtl();
  const { top } = useSafeAreaInsets();
  return (
    <View style={[styles.header, { paddingTop: top + space.s }]}>
      {onBack && <IconButton icon={rtl ? 'arrow-forward' : 'arrow-back'} label={t('back')} onPress={onBack} color={palette.text} />}
      {leading}
      <View style={styles.titles}>
        <Text accessibilityRole="header" numberOfLines={2} style={styles.title}>
          {title}
        </Text>
        {!!subtitle && <Text style={styles.subtitle}>{subtitle}</Text>}
      </View>
      {children}
    </View>
  );
}

/** The same look for the headers that the navigator draws. */
export const headerOptions = {
  headerStyle: { backgroundColor: palette.card },
  headerTintColor: palette.text,
  headerTitleStyle: { color: palette.text, fontSize: 20, fontWeight: '700' },
  headerShadowVisible: false,
} as const;

const styles = StyleSheet.create({
  header: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: space.s,
    paddingHorizontal: space.l,
    paddingBottom: space.s,
    backgroundColor: palette.card,
  },
  titles: { flex: 1, minHeight: TOUCH, justifyContent: 'center' },
  title: { ...type.heading, color: palette.text },
  subtitle: { ...type.small, color: palette.muted },
});
