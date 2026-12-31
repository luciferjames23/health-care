import { ScrollView, StyleSheet, Text } from 'react-native';

import { Popup } from './Popup';
import { palette, radius, space, type } from '../ui';
import { ActionButton } from './ui';

interface Props {
  title: string;
  text?: string;
  confirmTitle: string;
  cancelTitle: string;
  busy?: boolean;
  /** A red button. */
  danger?: boolean;
  onConfirm: () => void;
  onClose: () => void;
}

export function ConfirmDialog({
  title,
  text,
  confirmTitle,
  cancelTitle,
  busy = false,
  danger = false,
  onConfirm,
  onClose,
}: Props) {
  const close = () => {
    if (!busy) onClose();
  };
  return (
    <Popup onClose={close}>
      {/* Scrolls when a long translation does not fit on a small phone. */}
      <ScrollView style={styles.sheet} contentContainerStyle={styles.content}>
        <Text style={styles.title}>{title}</Text>
        {!!text && <Text style={styles.text}>{text}</Text>}
        <ActionButton title={confirmTitle} busy={busy} danger={danger} onPress={onConfirm} />
        <ActionButton title={cancelTitle} onPress={close} disabled={busy} secondary />
      </ScrollView>
    </Popup>
  );
}

const styles = StyleSheet.create({
  sheet: { flexGrow: 0, borderRadius: radius.l, backgroundColor: palette.card },
  content: { padding: space.l, gap: space.m },
  title: { ...type.heading, color: palette.text },
  text: { ...type.body, color: palette.text },
});
