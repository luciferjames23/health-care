import { useLocalSearchParams, useRouter } from 'expo-router';
import { useState } from 'react';
import { ScrollView, StyleSheet, Text, View } from 'react-native';

import { messageFor } from '../../../api/errors';
import type { Appointment } from '../../../api/types';
import { useGet } from '../../../api/useGet';
import { CancelDialog } from '../../../appointments/CancelDialog';
import { useAppointmentChanges } from '../../../appointments/ChangesContext';
import { StatusBadge } from '../../../appointments/StatusBadge';
import { ActionButton, colors, Detail, LoadState } from '../../../components/ui';
import { formatDate } from '../../../formatDate';

/** `outcome` comes from the reschedule screen: RESCHEDULED or an error code. */
type Params = { id: string; outcome?: string };

export default function AppointmentDetailScreen() {
  const router = useRouter();
  const { id, outcome } = useLocalSearchParams<Params>();
  const { version } = useAppointmentChanges();
  const { data, loading, error, reload } = useGet<Appointment>(`/appointments/${encodeURIComponent(id)}`, version);
  const [cancelling, setCancelling] = useState(false);
  const [cancelMessage, setCancelMessage] = useState<string | null>(null);

  const outcomeMessage =
    outcome && (outcome === 'RESCHEDULED' ? 'Your appointment is rescheduled.' : messageFor(outcome));
  const message = cancelMessage ?? outcomeMessage;

  return (
    <ScrollView contentContainerStyle={styles.container}>
      {!!message && <Text style={styles.message}>{message}</Text>}
      <LoadState loading={loading} error={error} empty={!data} emptyText="" onRetry={reload}>
        {data && (
          <>
            <View style={styles.card}>
              <StatusBadge status={data.status} />
              <Detail label="Doctor" value={data.doctor_name ?? '-'} />
              <Detail label="Department" value={data.department ?? '-'} />
              <Detail label="Date" value={data.date ? formatDate(data.date, true) : '-'} />
              <Detail label="Time" value={data.time ?? '-'} />
              <Detail label="Patient" value={data.patient_name} />
              {!!data.reason && <Detail label="Reason for the visit" value={data.reason} />}
              <Detail label="Booking number" value={data.booking_id} />
            </View>
            {data.can_reschedule && (
              <ActionButton
                title="Reschedule"
                onPress={() => router.push({ pathname: '/appointments/reschedule/[id]', params: { id } })}
              />
            )}
            {data.can_cancel && (
              <ActionButton title="Cancel appointment" onPress={() => setCancelling(true)} secondary />
            )}
          </>
        )}
      </LoadState>
      {/* Outside LoadState: the dialog stays open while the appointment is loaded again behind it. */}
      {cancelling && (
        <CancelDialog
          bookingId={id}
          onClose={() => setCancelling(false)}
          onDone={(text) => {
            setCancelling(false);
            setCancelMessage(text);
          }}
        />
      )}
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  container: { padding: 16, gap: 12 },
  message: { color: colors.text, fontSize: 16, fontWeight: '600' },
  card: { padding: 16, gap: 12, borderRadius: 8, backgroundColor: colors.card },
});
