import Ionicons from '@expo/vector-icons/Ionicons';
import type { ReactNode } from 'react';
import { Pressable, StyleSheet, Text, View } from 'react-native';

import { useRtl } from '../i18n/LanguageContext';
import { IconBubble, type IconName } from './Icon';
import { palette, radius, shadow, space, TOUCH, type } from './theme';

interface ListRowProps {
  title: string;
  subtitle?: string;
  icon?: IconName;
  /** In place of the icon, such as an avatar. */
  leading?: ReactNode;
  /** Red, such as for signing out. */
  danger?: boolean;
  /** Inside a ListGroup, which is the card. */
  flat?: boolean;
  onPress: () => void;
  disabled?: boolean;
}

/** A tappable card in a list. */
export function ListRow({ title, subtitle, icon, leading, danger = false, flat = false, onPress, disabled = false }: ListRowProps) {
  const rtl = useRtl();
  return (
    <Pressable
      accessibilityRole="button"
      accessibilityLabel={title}
      accessibilityState={{ disabled }}
      disabled={disabled}
      onPress={onPress}
      style={({ pressed }) => [styles.row, !flat && styles.card, (pressed || disabled) && styles.dimmed]}
    >
      {leading ?? (icon && <IconBubble name={icon} size={20} tone={danger ? 'danger' : undefined} />)}
      <View style={styles.lines}>
        <Text style={[styles.title, danger && styles.danger]}>{title}</Text>
        {/* Every line is a text of its own: each has its own direction in a right-to-left language. */}
        {subtitle?.split('\n').map((line, index) => (
          <Text key={index} style={styles.subtitle}>
            {line}
          </Text>
        ))}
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
  },
  card: { borderRadius: radius.l, backgroundColor: palette.card, ...shadow },
  dimmed: { opacity: 0.6 },
  lines: { flex: 1, gap: 2 },
  title: { ...type.strong, color: palette.text },
  danger: { color: palette.danger },
  subtitle: { ...type.small, color: palette.muted },
});
