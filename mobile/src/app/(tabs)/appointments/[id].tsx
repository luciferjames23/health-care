import { useLocalSearchParams, useRouter } from 'expo-router';
import { useState } from 'react';
import { ScrollView, StyleSheet, Text, View } from 'react-native';

import { errorKey } from '../../../api/errors';
import type { Appointment } from '../../../api/types';
import { useGet } from '../../../api/useGet';
import { CancelDialog } from '../../../appointments/CancelDialog';
import { useAppointmentChanges } from '../../../appointments/ChangesContext';
import { StatusBadge } from '../../../appointments/StatusBadge';
import { ActionButton, colors, Detail, LoadState } from '../../../components/ui';
import { formatClock, formatDate } from '../../../formatDate';
import { useTranslate } from '../../../i18n/LanguageContext';
import type { TextKey } from '../../../i18n/strings';

/** `outcome` comes from the reschedule screen: RESCHEDULED or an error code. */
type Params = { id: string; outcome?: string };

export default function AppointmentDetailScreen() {
  const router = useRouter();
  const t = useTranslate();
  const { id, outcome } = useLocalSearchParams<Params>();
  const { version } = useAppointmentChanges();
  const { data, loading, error, reload } = useGet<Appointment>(`/appointments/${encodeURIComponent(id)}`, version);
  const [cancelling, setCancelling] = useState(false);
  const [cancelMessage, setCancelMessage] = useState<TextKey | null>(null);

  const outcomeMessage = outcome && (outcome === 'RESCHEDULED' ? 'appointmentRescheduled' : errorKey(outcome));
  const message = cancelMessage ?? outcomeMessage;

  return (
    <ScrollView contentContainerStyle={styles.container}>
      {!!message && <Text style={styles.message}>{t(message)}</Text>}
      <LoadState loading={loading} error={error} empty={!data} emptyText="" onRetry={reload}>
        {data && (
          <>
            <View style={styles.card}>
              <StatusBadge status={data.status} />
              <Detail label={t('doctor')} value={data.doctor_name ?? '-'} />
              <Detail label={t('department')} value={data.department ?? '-'} />
              <Detail label={t('date')} value={data.date ? formatDate(t, data.date, true) : '-'} />
              <Detail label={t('time')} value={data.time ? formatClock(t, data.time) : '-'} />
              <Detail label={t('patient')} value={data.patient_name} />
              {!!data.reason && <Detail label={t('reasonForVisit')} value={data.reason} />}
              <Detail label={t('bookingNumber')} value={data.booking_id} />
            </View>
            {data.can_reschedule && (
              <ActionButton
                title={t('reschedule')}
                onPress={() => router.push({ pathname: '/appointments/reschedule/[id]', params: { id } })}
              />
            )}
            {data.can_cancel && (
              <ActionButton title={t('cancelAppointment')} onPress={() => setCancelling(true)} secondary />
            )}
          </>
        )}
      </LoadState>
      {/* Outside LoadState: the dialog stays open while the appointment is loaded again behind it. */}
      {cancelling && (
        <CancelDialog
          bookingId={id}
          onClose={() => setCancelling(false)}
          onDone={(key) => {
            setCancelling(false);
            setCancelMessage(key);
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
