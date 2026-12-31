import { useState } from 'react';
import { ScrollView, StyleSheet, Text } from 'react-native';

import { api } from '../api/client';
import { errorKey, errorText } from '../api/errors';
import { useSingleRequest } from '../auth/useSingleRequest';
import { Popup } from '../components/Popup';
import { ActionButton, colors, ReasonInput } from '../components/ui';
import { useTranslate } from '../i18n/LanguageContext';
import type { TextKey } from '../i18n/strings';
import { useAppointmentChanges } from './ChangesContext';

// The server requires a reason, but here it is optional. In English for the hospital's staff.
const DEFAULT_REASON = 'Cancelled by the patient in the mobile app';

interface CancelDialogProps {
  bookingId: string;
  onClose: () => void;
  /** The appointment is cancelled, or cannot be cancelled any more. */
  onDone: (message: TextKey) => void;
}

export function CancelDialog({ bookingId, onClose, onDone }: CancelDialogProps) {
  const t = useTranslate();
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
    if (cancelled) onDone('appointmentCancelled');
    else if (failure?.error_code === 'ALREADY_CANCELLED') onDone(errorKey(failure.error_code));
    // The server has no separate code for an appointment that is completed or has already started.
    else if (failure?.error_code === 'VALIDATION_ERROR') onDone(errorKey('CANNOT_CANCEL'));
  };

  const close = () => {
    if (!busy) onClose();
  };

  return (
    <Popup onClose={close}>
      <ScrollView style={styles.sheet} contentContainerStyle={styles.content} keyboardShouldPersistTaps="handled">
        <Text style={styles.title}>{t('cancelQuestion')}</Text>
        <Text style={styles.text}>{t('cancelExplained')}</Text>
        <ReasonInput label={t('reasonForCancelling')} value={reason} onChangeText={setReason} editable={!busy} />
        {error && <Text style={styles.error}>{errorText(error, t)}</Text>}
        <ActionButton title={t('yesCancel')} onPress={() => void cancel()} busy={busy} />
        <ActionButton title={t('keepAppointment')} onPress={close} disabled={busy} secondary />
      </ScrollView>
    </Popup>
  );
}

const styles = StyleSheet.create({
  sheet: { flexGrow: 0, borderRadius: 12, backgroundColor: colors.card },
  content: { padding: 20, gap: 12 },
  title: { color: colors.text, fontSize: 18, fontWeight: '700' },
  text: { color: colors.text },
  error: { color: colors.error, fontSize: 16 },
});
