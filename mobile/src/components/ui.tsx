import type { ReactNode } from 'react';
import { ActivityIndicator, StyleSheet, Text, View } from 'react-native';

import { errorText, type AppError } from '../api/errors';
import { useTranslate } from '../i18n/LanguageContext';
import { Button, EmptyState, ErrorBanner, FormField, ListRow, palette, space, type, useTheme, type IconName } from '../ui';

/** The colours that every hospital has. The primary colour is the hospital's own: see useTheme. */
export const colors = {
  background: palette.background,
  card: palette.card,
  text: palette.text,
  muted: palette.muted,
  border: palette.border,
  error: palette.danger,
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

export function ActionButton({ busy, secondary, danger, ...button }: ActionButtonProps) {
  return <Button {...button} loading={busy} variant={danger ? 'danger' : secondary ? 'secondary' : 'primary'} />;
}

/** A tappable card in a list. */
export const Row = ListRow;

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
  return (
    <FormField
      label={label}
      optional
      multiline
      maxLength={500}
      value={value}
      onChangeText={onChangeText}
      editable={editable}
    />
  );
}

interface LoadStateProps {
  loading: boolean;
  error?: AppError | null;
  empty: boolean;
  emptyText: string;
  emptyIcon?: IconName;
  onRetry: () => void;
  children: ReactNode;
}

/** Spinner, error with "Try again", empty text, or the content. */
export function LoadState({ loading, error, empty, emptyText, emptyIcon, onRetry, children }: LoadStateProps) {
  const t = useTranslate();
  const { primary } = useTheme();
  if (loading) return <ActivityIndicator accessibilityLabel={t('loading')} size="large" color={primary} style={styles.state} />;
  if (error) {
    return (
      <View style={styles.state}>
        <ErrorBanner text={errorText(error, t)} onRetry={onRetry} />
      </View>
    );
  }
  if (empty) return emptyText ? <EmptyState icon={emptyIcon} text={emptyText} /> : null;
  return children;
}

const styles = StyleSheet.create({
  label: { ...type.small, color: colors.muted },
  value: { ...type.strong, color: colors.text },
  state: { marginVertical: space.l },
});
