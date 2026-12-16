import { useState } from 'react';
import { KeyboardAvoidingView, Modal, ScrollView, StyleSheet, Text } from 'react-native';

import { api } from '../api/client';
import { messageFor } from '../api/errors';
import { useSingleRequest } from '../auth/useSingleRequest';
import { ActionButton, colors, ReasonInput } from '../components/ui';
import { useAppointmentChanges } from './ChangesContext';

// The server requires a reason, but here it is optional.
const DEFAULT_REASON = 'Cancelled by the patient in the mobile app';

interface CancelDialogProps {
  bookingId: string;
  onClose: () => void;
  /** The appointment is cancelled, or cannot be cancelled any more. */
  onDone: (message: string) => void;
}

export function CancelDialog({ bookingId, onClose, onDone }: CancelDialogProps) {
  const { changed } = useAppointmentChanges();
  const { busy, error, run } = useSingleRequest();
  const [reason, setReason] = useState('');

  const cancel = async () => {
    let cancelled = false;
    const failure = await run(async () => {
      await api.post(`/appointments/${encodeURIComponent(bookingId)}/cancel`, {
        reason: reason.trim() || DEFAULT_REASON,
      });
      cancelled = true;
    });
    if (!cancelled && !failure) return; // an extra tap, ignored
    changed();
    if (cancelled) onDone('Your appointment is cancelled.');
    else if (failure?.error_code === 'ALREADY_CANCELLED') onDone(failure.message);
    // The server has no separate code for an appointment that is completed or has already started.
    else if (failure?.error_code === 'VALIDATION_ERROR') onDone(messageFor('CANNOT_CANCEL'));
  };

  const close = () => {
    if (!busy) onClose();
  };

  return (
    <Modal visible transparent animationType="fade" onRequestClose={close}>
      <KeyboardAvoidingView style={styles.backdrop} behavior="padding">
        <ScrollView style={styles.sheet} contentContainerStyle={styles.content} keyboardShouldPersistTaps="handled">
          <Text style={styles.title}>Cancel this appointment?</Text>
          <Text style={styles.text}>Your time will be free for someone else. This cannot be undone.</Text>
          <ReasonInput label="Reason for cancelling" value={reason} onChangeText={setReason} editable={!busy} />
          {error && <Text style={styles.error}>{error.message}</Text>}
          <ActionButton title="Yes, cancel it" onPress={() => void cancel()} busy={busy} />
          <ActionButton title="Keep appointment" onPress={close} disabled={busy} secondary />
        </ScrollView>
      </KeyboardAvoidingView>
    </Modal>
  );
}

const styles = StyleSheet.create({
  backdrop: { flex: 1, justifyContent: 'center', padding: 24, backgroundColor: 'rgba(0, 0, 0, 0.4)' },
  sheet: { flexGrow: 0, borderRadius: 12, backgroundColor: colors.card },
  content: { padding: 20, gap: 12 },
  title: { color: colors.text, fontSize: 18, fontWeight: '700' },
  text: { color: colors.text },
  error: { color: colors.error, fontSize: 16 },
});
