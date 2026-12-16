import { Modal, StyleSheet, Text, View } from 'react-native';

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
    <Modal visible transparent animationType="fade" onRequestClose={close}>
      <View style={styles.backdrop}>
        <View style={styles.sheet}>
          <Text style={styles.title}>{title}</Text>
          {!!text && <Text style={styles.text}>{text}</Text>}
          <ActionButton title={confirmTitle} busy={busy} danger={danger} onPress={onConfirm} />
          <ActionButton title={cancelTitle} onPress={close} disabled={busy} secondary />
        </View>
      </View>
    </Modal>
  );
}

const styles = StyleSheet.create({
  backdrop: { flex: 1, justifyContent: 'center', padding: 24, backgroundColor: 'rgba(0, 0, 0, 0.4)' },
  sheet: { padding: 20, gap: 12, borderRadius: 12, backgroundColor: colors.card },
  title: { color: colors.text, fontSize: 18, fontWeight: '700' },
  text: { color: colors.text },
});
