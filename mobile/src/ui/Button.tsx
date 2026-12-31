import Ionicons from '@expo/vector-icons/Ionicons';
import { ActivityIndicator, Pressable, StyleSheet, Text, View } from 'react-native';

import type { IconName } from './Icon';
import { radius, space, TOUCH, type } from './theme';
import { useTheme } from './ThemeContext';

export interface ButtonProps {
  title: string;
  /** Smaller, below the title. Both wrap when they are long. */
  subtitle?: string;
  onPress: () => void;
  variant?: 'primary' | 'secondary' | 'danger' | 'text';
  icon?: IconName;
  /** Shows a spinner and disables the button. */
  loading?: boolean;
  /** Disabled without a spinner, while another button's request is running. */
  disabled?: boolean;
  /** When the title alone does not say what the button is for. */
  accessibilityLabel?: string;
}

export function Button({
  title,
  subtitle,
  onPress,
  variant = 'primary',
  icon,
  loading = false,
  disabled = false,
  accessibilityLabel = subtitle ? `${title}, ${subtitle}` : title,
}: ButtonProps) {
  const colors = useTheme();
  const blocked = loading || disabled;
  const filled = variant === 'primary' || variant === 'danger';
  const color = filled ? colors.onPrimary : colors.primary;
  const look = {
    primary: { backgroundColor: colors.primary, borderColor: colors.primary },
    secondary: { backgroundColor: colors.card, borderColor: colors.primary },
    danger: { backgroundColor: colors.danger, borderColor: colors.danger },
    text: { backgroundColor: 'transparent', borderColor: 'transparent' },
  }[variant];
  return (
    <Pressable
      accessibilityRole="button"
      accessibilityLabel={accessibilityLabel}
      accessibilityState={{ disabled: blocked, busy: loading }}
      disabled={blocked}
      onPress={onPress}
      style={({ pressed }) => [styles.button, look, (pressed || blocked) && styles.dimmed]}
    >
      {loading ? <ActivityIndicator color={color} /> : icon && <Ionicons name={icon} color={color} size={20} />}
      <View style={styles.lines}>
        <Text style={[styles.title, { color }]}>{title}</Text>
        {!!subtitle && <Text style={[styles.subtitle, { color: filled ? color : colors.muted }]}>{subtitle}</Text>}
      </View>
    </Pressable>
  );
}

const styles = StyleSheet.create({
  button: {
    minHeight: TOUCH,
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    gap: space.s,
    paddingVertical: 11,
    paddingHorizontal: space.l,
    borderRadius: radius.m,
    borderWidth: 1,
  },
  dimmed: { opacity: 0.6 },
  // Long translations wrap inside the button.
  lines: { flexShrink: 1 },
  title: { ...type.strong, textAlign: 'center' },
  subtitle: { ...type.small, textAlign: 'center' },
});
