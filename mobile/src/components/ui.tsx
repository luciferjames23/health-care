import Ionicons from '@expo/vector-icons/Ionicons';
import type { ReactNode } from 'react';
import { ActivityIndicator, Pressable, StyleSheet, Text, TextInput, View } from 'react-native';

import { errorText, type AppError } from '../api/errors';
import { useRtl, useTranslate } from '../i18n/LanguageContext';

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
  /** Smaller, below the title. Both wrap when they are long. */
  subtitle?: string;
  onPress: () => void;
  /** Shows a spinner and disables the button. */
  busy?: boolean;
  secondary?: boolean;
  /** Red. */
  danger?: boolean;
  /** Disabled without a spinner, while another button's request is running. */
  disabled?: boolean;
}

export function ActionButton({
  title,
  subtitle,
  onPress,
  busy = false,
  secondary = false,
  danger = false,
  disabled = false,
}: ActionButtonProps) {
  const blocked = busy || disabled;
  return (
    <Pressable
      accessibilityRole="button"
      accessibilityLabel={subtitle ? `${title}, ${subtitle}` : title}
      accessibilityState={{ disabled: blocked, busy }}
      disabled={blocked}
      onPress={onPress}
      style={({ pressed }) => [
        styles.button,
        secondary && styles.secondary,
        danger && styles.danger,
        (pressed || blocked) && styles.dimmed,
      ]}
    >
      {busy && <ActivityIndicator color={secondary ? colors.primary : '#FFFFFF'} />}
      {subtitle ? (
        <View style={styles.buttonLines}>
          <Text style={[styles.buttonText, secondary && styles.secondaryText]}>{title}</Text>
          <Text style={[styles.buttonSubtitle, secondary && styles.buttonSubtitleSecondary]}>{subtitle}</Text>
        </View>
      ) : (
        <Text style={[styles.buttonText, secondary && styles.secondaryText]}>{title}</Text>
      )}
    </Pressable>
  );
}

interface RowProps {
  title: string;
  subtitle?: string;
  onPress: () => void;
  disabled?: boolean;
}

/** A tappable card in a list. */
export function Row({ title, subtitle, onPress, disabled = false }: RowProps) {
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
      <View style={styles.rowText}>
        <Text style={styles.rowTitle}>{title}</Text>
        {!!subtitle && <Text style={styles.rowSubtitle}>{subtitle}</Text>}
      </View>
      <Ionicons name={rtl ? 'chevron-back' : 'chevron-forward'} color={colors.muted} size={20} />
    </Pressable>
  );
}

/** A label with its value below. */
export function Detail({ label, value }: { label: string; value: string }) {
  return (
    <View>
      <Text style={styles.label}>{label}</Text>
      <Text style={styles.value}>{value}</Text>
    </View>
  );
}

interface ReasonInputProps {
  label: string;
  value: string;
  onChangeText: (text: string) => void;
  editable: boolean;
}

/** An optional reason. The server accepts up to 500 characters. */
export function ReasonInput({ label, value, onChangeText, editable }: ReasonInputProps) {
  const t = useTranslate();
  return (
    <>
      <Text style={styles.label}>{`${label} ${t('optional')}`}</Text>
      <TextInput
        style={styles.input}
        accessibilityLabel={label}
        multiline
        maxLength={500}
        value={value}
        onChangeText={onChangeText}
        editable={editable}
      />
    </>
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
  const t = useTranslate();
  if (loading) return <ActivityIndicator accessibilityLabel={t('loading')} size="large" style={styles.state} />;
  if (error) {
    return (
      <View style={styles.state}>
        <Text style={styles.error}>{errorText(error, t)}</Text>
        <ActionButton title={t('tryAgain')} onPress={onRetry} secondary />
      </View>
    );
  }
  if (empty) return <Text style={[styles.state, styles.empty]}>{emptyText}</Text>;
  return children;
}

const styles = StyleSheet.create({
  button: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    gap: 8,
    padding: 14,
    borderRadius: 8,
    backgroundColor: colors.primary,
  },
  // Long translations wrap inside the button.
  buttonText: { flexShrink: 1, color: '#FFFFFF', fontSize: 16, fontWeight: '600', textAlign: 'center' },
  buttonLines: { flexShrink: 1, gap: 2 },
  buttonSubtitle: { color: '#FFFFFF', fontSize: 12, textAlign: 'center' },
  buttonSubtitleSecondary: { color: colors.muted },
  secondary: { backgroundColor: colors.card, borderWidth: 1, borderColor: colors.primary },
  secondaryText: { color: colors.primary },
  danger: { backgroundColor: colors.error },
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
  label: { color: colors.muted },
  value: { color: colors.text, fontSize: 17, fontWeight: '600' },
  input: {
    minHeight: 80,
    padding: 12,
    borderWidth: 1,
    borderColor: colors.border,
    borderRadius: 8,
    backgroundColor: colors.card,
    color: colors.text,
    fontSize: 16,
    textAlignVertical: 'top',
  },
  state: { marginVertical: 24, gap: 12 },
  empty: { color: colors.muted, textAlign: 'center' },
  error: { color: colors.error, textAlign: 'center' },
});
