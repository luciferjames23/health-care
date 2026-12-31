import type { ReactNode } from 'react';
import { KeyboardAvoidingView, Modal, StyleSheet } from 'react-native';

import { useRtl } from '../i18n/LanguageContext';

/** A dialog above the screen. It is a window of its own, so it needs its own text direction. */
export function Popup({ visible = true, onClose, children }: { visible?: boolean; onClose: () => void; children: ReactNode }) {
  const direction = useRtl() ? 'rtl' : 'ltr';
  return (
    <Modal visible={visible} transparent animationType="fade" onRequestClose={onClose}>
      <KeyboardAvoidingView testID="popup" style={[styles.backdrop, { direction }]} behavior="padding">
        {children}
      </KeyboardAvoidingView>
    </Modal>
  );
}

const styles = StyleSheet.create({
  backdrop: { flex: 1, justifyContent: 'center', padding: 24, backgroundColor: 'rgba(0, 0, 0, 0.4)' },
});
