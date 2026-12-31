import { ScrollView, StyleSheet, Text } from 'react-native';

import { Popup } from './Popup';
import { ActionButton, colors } from './ui';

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
  sheet: { flexGrow: 0, borderRadius: 12, backgroundColor: colors.card },
  content: { padding: 20, gap: 12 },
  title: { color: colors.text, fontSize: 18, fontWeight: '700' },
  text: { color: colors.text },
});
