import { useLocalSearchParams, useRouter } from 'expo-router';
import { useState } from 'react';
import { ScrollView, StyleSheet } from 'react-native';

import { errorKey } from '../../../api/errors';
import type { Appointment } from '../../../api/types';
import { useGet } from '../../../api/useGet';
import { CancelDialog } from '../../../appointments/CancelDialog';
import { useAppointmentChanges } from '../../../appointments/ChangesContext';
import { StatusBadge } from '../../../appointments/StatusBadge';
import { SummaryRow } from '../../../components/CardParts';
import { PersonSummary } from '../../../components/PersonSummary';
import { Notice } from '../../../components/Notice';
import { ActionButton, LoadState } from '../../../components/ui';
import { formatClock, formatDate } from '../../../formatDate';
import { useTranslate } from '../../../i18n/LanguageContext';
import type { TextKey } from '../../../i18n/strings';
import { Card, Divider, space } from '../../../ui';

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
  const succeeded = message === 'appointmentCancelled' || message === 'appointmentRescheduled';

  return (
    <ScrollView contentContainerStyle={styles.container}>
      {!!message && <Notice tone={succeeded ? 'success' : 'info'} text={t(message)} />}
      <LoadState loading={loading} error={error} empty={!data} emptyText="" onRetry={reload}>
        {data && (
          <>
            <Card>
              <PersonSummary name={data.doctor_name ?? '-'} lines={[data.department]} />
              <StatusBadge status={data.status} />
              <Divider />
              <SummaryRow label={t('date')} value={data.date ? formatDate(t, data.date, true) : '-'} />
              <SummaryRow label={t('time')} value={data.time ? formatClock(t, data.time) : '-'} />
              <SummaryRow label={t('patient')} value={data.patient_name} />
              {!!data.reason && <SummaryRow label={t('reasonForVisit')} value={data.reason} />}
              <SummaryRow label={t('bookingNumber')} value={data.booking_id} />
            </Card>
            {data.can_reschedule && (
              <ActionButton
                title={t('reschedule')}
                icon="calendar-outline"
                onPress={() => router.push({ pathname: '/appointments/reschedule/[id]', params: { id } })}
              />
            )}
            {data.can_cancel && (
              <ActionButton title={t('cancelAppointment')} icon="close-circle-outline" onPress={() => setCancelling(true)} secondary />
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

const styles = StyleSheet.create({ container: { padding: space.l, gap: space.m } });
