import { useLocalSearchParams, useRouter } from 'expo-router';
import { useEffect, useRef, useState, type ComponentRef } from 'react';
import { Alert, KeyboardAvoidingView, ScrollView, StyleSheet, Text, View } from 'react-native';

import { api } from '../../../../api/client';
import { messageFor } from '../../../../api/errors';
import type { Appointment, AppointmentReschedule } from '../../../../api/types';
import { useGet } from '../../../../api/useGet';
import { useAppointmentChanges } from '../../../../appointments/ChangesContext';
import { useSingleRequest } from '../../../../auth/useSingleRequest';
import { SlotPicker } from '../../../../components/SlotPicker';
import { ActionButton, colors, Detail, LoadState, ReasonInput } from '../../../../components/ui';
import { formatDate } from '../../../../formatDate';

// The chosen time cannot be booked: load the times again and choose another one.
const CHOOSE_AGAIN = ['SLOT_TAKEN', 'SLOT_IN_PAST', 'DOCTOR_UNAVAILABLE'];
// The server requires a reason, but here it is optional. The patient can see it in a notification.
const DEFAULT_REASON = 'Rescheduled by the patient in the mobile app';
// About the height of the status bar and title bar above this screen.
const HEADER_SPACE = 100;

export default function RescheduleScreen() {
  const router = useRouter();
  const { id } = useLocalSearchParams<{ id: string }>();
  const path = `/appointments/${encodeURIComponent(id)}`;
  const { changed } = useAppointmentChanges();
  const { data, loading, error: loadError, reload } = useGet<Appointment>(path);
  const { busy, error, run, clearError } = useSingleRequest();
  const [chosen, setChosen] = useState<{ date: string; time: string } | null>(null);
  const [reason, setReason] = useState('');
  const [attempt, setAttempt] = useState(0);
  const scroll = useRef<ComponentRef<typeof ScrollView>>(null);

  // Leaving this screen does not stop a request that was already sent.
  const open = useRef(false);
  useEffect(() => {
    open.current = true;
    return () => {
      open.current = false;
    };
  }, []);

  const showAppointment = (outcome: string) =>
    router.dismissTo({ pathname: '/appointments/[id]', params: { id, outcome } });

  const reschedule = async () => {
    if (!chosen) return;
    const body: AppointmentReschedule = { ...chosen, reason: reason.trim() || DEFAULT_REASON };
    let done = false;
    const failure = await run(async () => {
      await api.post(`${path}/reschedule`, body);
      done = true;
    });
    if (!done && !failure) return; // an extra tap, ignored
    changed();

    if (!open.current) {
      if (done) Alert.alert('Appointment rescheduled', `${formatDate(body.date)}, ${body.time}`);
      else if (failure && failure.error_code !== 'UNAUTHORIZED') Alert.alert('Not confirmed', failure.message);
    } else if (done) {
      showAppointment('RESCHEDULED');
    } else if (failure?.error_code === 'CANNOT_RESCHEDULE') {
      showAppointment(failure.error_code);
    } else if (failure && CHOOSE_AGAIN.includes(failure.error_code)) {
      setChosen(null);
      setAttempt((current) => current + 1);
      scroll.current?.scrollTo({ y: 0 }); // the message is at the top
    }
    // Anything else, such as no connection: the form stays. Sending the same time again is safe.
  };

  return (
    <KeyboardAvoidingView style={styles.screen} behavior="padding" keyboardVerticalOffset={HEADER_SPACE}>
      <ScrollView ref={scroll} contentContainerStyle={styles.container} keyboardShouldPersistTaps="handled">
        <LoadState loading={loading} error={loadError} empty={!data} emptyText="" onRetry={reload}>
          {data && (
            <View style={styles.card}>
              <Detail label="Doctor" value={[data.doctor_name, data.department].filter(Boolean).join(', ') || '-'} />
              <Detail
                label="Current date and time"
                value={[data.date && formatDate(data.date), data.time].filter(Boolean).join(', ') || '-'}
              />
            </View>
          )}
          {data?.can_reschedule && data.doctor_id ? (
            <>
              {error && !chosen && <Text style={styles.error}>{error.message}</Text>}
              <SlotPicker
                doctorId={data.doctor_id}
                version={String(attempt)}
                chosenTime={chosen?.time}
                disabled={busy}
                onDate={() => {
                  clearError();
                  setChosen(null);
                }}
                onTime={(date, time) => {
                  clearError();
                  setChosen({ date, time });
                }}
              />
              {chosen && (
                <View style={styles.form}>
                  <Detail label="New date and time" value={`${formatDate(chosen.date)}, ${chosen.time}`} />
                  <ReasonInput
                    label="Reason for rescheduling"
                    value={reason}
                    onChangeText={setReason}
                    editable={!busy}
                  />
                  {error && <Text style={styles.error}>{error.message}</Text>}
                  <ActionButton title="Confirm new time" onPress={() => void reschedule()} busy={busy} />
                </View>
              )}
            </>
          ) : (
            <Text style={styles.error}>{messageFor('CANNOT_RESCHEDULE')}</Text>
          )}
        </LoadState>
      </ScrollView>
    </KeyboardAvoidingView>
  );
}

const styles = StyleSheet.create({
  screen: { flex: 1 },
  container: { padding: 16 },
  card: { padding: 16, gap: 12, borderRadius: 8, backgroundColor: colors.card },
  form: { marginTop: 20, gap: 12 },
  error: { color: colors.error, fontSize: 16, fontWeight: '600', marginTop: 12 },
});
