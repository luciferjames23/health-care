import type { ReactNode } from 'react';
import { ActivityIndicator, Pressable, StyleSheet, Text, View } from 'react-native';

import type { AppError } from '../api/errors';

export const colors = {
  background: '#F3F4F6',
  card: '#FFFFFF',
  text: '#111827',
  muted: '#4B5563',
  border: '#D1D5DB',
  primary: '#1D4ED8',
  error: '#B91C1C',
};

interface ActionButtonProps {
  title: string;
  onPress: () => void;
  /** Shows a spinner and disables the button. */
  busy?: boolean;
  secondary?: boolean;
}

export function ActionButton({ title, onPress, busy = false, secondary = false }: ActionButtonProps) {
  return (
    <Pressable
      accessibilityRole="button"
      accessibilityLabel={title}
      accessibilityState={{ disabled: busy, busy }}
      disabled={busy}
      onPress={onPress}
      style={({ pressed }) => [styles.button, secondary && styles.secondary, (pressed || busy) && styles.dimmed]}
    >
      {busy && <ActivityIndicator color={secondary ? colors.primary : '#FFFFFF'} />}
      <Text style={[styles.buttonText, secondary && styles.secondaryText]}>{title}</Text>
    </Pressable>
  );
}

/** A tappable card in a list. */
export function Row({ title, subtitle, onPress }: { title: string; subtitle?: string; onPress: () => void }) {
  return (
    <Pressable
      accessibilityRole="button"
      accessibilityLabel={title}
      onPress={onPress}
      style={({ pressed }) => [styles.row, pressed && styles.dimmed]}
    >
      <View style={styles.rowText}>
        <Text style={styles.rowTitle}>{title}</Text>
        {!!subtitle && <Text style={styles.rowSubtitle}>{subtitle}</Text>}
      </View>
      <Text style={styles.arrow}>›</Text>
    </Pressable>
  );
}

interface LoadStateProps {
  loading: boolean;
  error?: AppError | null;
  empty: boolean;
  emptyText: string;
  onRetry: () => void;
  children: ReactNode;
}

/** Spinner, error with "Try again", empty text, or the content. */
export function LoadState({ loading, error, empty, emptyText, onRetry, children }: LoadStateProps) {
  if (loading) return <ActivityIndicator accessibilityLabel="Loading" size="large" style={styles.state} />;
  if (error) {
    return (
      <View style={styles.state}>
        <Text style={styles.error}>{error.message}</Text>
        <ActionButton title="Try again" onPress={onRetry} secondary />
      </View>
    );
  }
  if (empty) return <Text style={[styles.state, styles.empty]}>{emptyText}</Text>;
  return children;
}

const styles = StyleSheet.create({
  button: {
    flexDirection: 'row',
    justifyContent: 'center',
    gap: 8,
    padding: 14,
    borderRadius: 8,
    backgroundColor: colors.primary,
  },
  buttonText: { color: '#FFFFFF', fontSize: 16, fontWeight: '600' },
  secondary: { backgroundColor: colors.card, borderWidth: 1, borderColor: colors.primary },
  secondaryText: { color: colors.primary },
  dimmed: { opacity: 0.6 },
  row: {
    flexDirection: 'row',
    alignItems: 'center',
    padding: 16,
    borderRadius: 8,
    borderWidth: 1,
    borderColor: colors.border,
    backgroundColor: colors.card,
  },
  rowText: { flex: 1, gap: 2 },
  rowTitle: { color: colors.text, fontSize: 16, fontWeight: '600' },
  rowSubtitle: { color: colors.muted },
  arrow: { color: colors.muted, fontSize: 22 },
  state: { marginVertical: 24, gap: 12 },
  empty: { color: colors.muted, textAlign: 'center' },
  error: { color: colors.error, textAlign: 'center' },
});
