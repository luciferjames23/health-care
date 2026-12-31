import type { ReactNode } from 'react';
import { StyleSheet, View } from 'react-native';

import { errorText, type AppError } from '../api/errors';
import { useTranslate } from '../i18n/LanguageContext';
import { Button, EmptyState, ErrorBanner, FormField, palette, SkeletonCard, space, type IconName } from '../ui';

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
  icon?: IconName;
  /** Disabled without a spinner, while another button's request is running. */
  disabled?: boolean;
}

export function ActionButton({ busy, secondary, danger, ...button }: ActionButtonProps) {
  return <Button {...button} loading={busy} variant={danger ? 'danger' : secondary ? 'secondary' : 'primary'} />;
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
  emptyAction?: { title: string; onPress: () => void };
  /** How many cards are shown while it loads. */
  skeletons?: number;
  onRetry: () => void;
  children: ReactNode;
}

/** Skeletons, error with "Try again", empty text, or the content. */
export function LoadState({ loading, error, empty, emptyText, emptyIcon, emptyAction, skeletons = 1, onRetry, children }: LoadStateProps) {
  const t = useTranslate();
  if (loading) return <SkeletonCard count={skeletons} />;
  if (error) {
    return (
      <View style={styles.state}>
        <ErrorBanner text={errorText(error, t)} onRetry={onRetry} />
      </View>
    );
  }
  if (empty) return emptyText ? <EmptyState icon={emptyIcon} text={emptyText} action={emptyAction} /> : null;
  return children;
}

const styles = StyleSheet.create({
  state: { marginVertical: space.l },
});
