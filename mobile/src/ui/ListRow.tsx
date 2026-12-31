import Ionicons from '@expo/vector-icons/Ionicons';
import { Pressable, StyleSheet, Text, View } from 'react-native';

import { useRtl } from '../i18n/LanguageContext';
import { IconBubble, type IconName } from './Icon';
import { palette, radius, shadow, space, TOUCH, type } from './theme';

interface ListRowProps {
  title: string;
  subtitle?: string;
  icon?: IconName;
  onPress: () => void;
  disabled?: boolean;
}

/** A tappable card in a list. */
export function ListRow({ title, subtitle, icon, onPress, disabled = false }: ListRowProps) {
  const rtl = useRtl();
  return (
    <Pressable
      accessibilityRole="button"
      accessibilityLabel={title}
      accessibilityState={{ disabled }}
      disabled={disabled}
      onPress={onPress}
      style={({ pressed }) => [styles.row, (pressed || disabled) && styles.dimmed]}
    >
      {icon && <IconBubble name={icon} size={20} />}
      <View style={styles.lines}>
        <Text style={styles.title}>{title}</Text>
        {!!subtitle && <Text style={styles.subtitle}>{subtitle}</Text>}
      </View>
      <Ionicons name={rtl ? 'chevron-back' : 'chevron-forward'} color={palette.muted} size={20} />
    </Pressable>
  );
}

const styles = StyleSheet.create({
  row: {
    minHeight: TOUCH,
    flexDirection: 'row',
    alignItems: 'center',
    gap: space.m,
    padding: space.l,
    borderRadius: radius.l,
    backgroundColor: palette.card,
    ...shadow,
  },
  dimmed: { opacity: 0.6 },
  lines: { flex: 1, gap: 2 },
  title: { ...type.strong, color: palette.text },
  subtitle: { ...type.small, color: palette.muted },
});
