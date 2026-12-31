import { useLocalSearchParams, useRouter } from 'expo-router';
import { useEffect, useRef, useState, type ComponentRef } from 'react';
import { Alert, type ScrollView } from 'react-native';

import { api } from '../../../../api/client';
import { errorKey, errorText } from '../../../../api/errors';
import type { Appointment, AppointmentReschedule } from '../../../../api/types';
import { useGet } from '../../../../api/useGet';
import { useAppointmentChanges } from '../../../../appointments/ChangesContext';
import { useSingleRequest } from '../../../../auth/useSingleRequest';
import { SummaryRow } from '../../../../components/CardParts';
import { PersonSummary } from '../../../../components/PersonSummary';
import { FormScreen } from '../../../../components/FormScreen';
import { Notice } from '../../../../components/Notice';
import { SlotPicker } from '../../../../components/SlotPicker';
import { ActionButton, LoadState, ReasonInput } from '../../../../components/ui';
import { formatWhen } from '../../../../formatDate';
import { useTranslate } from '../../../../i18n/LanguageContext';
import { Card, Divider } from '../../../../ui';

// The chosen time cannot be booked: load the times again and choose another one.
const CHOOSE_AGAIN = ['SLOT_TAKEN', 'SLOT_IN_PAST', 'DOCTOR_UNAVAILABLE'];
// The server requires a reason, but here it is optional. In English for the hospital's staff. The patient can see it in a notification.
const DEFAULT_REASON = 'Rescheduled by the patient in the mobile app';

export default function RescheduleScreen() {
  const router = useRouter();
  const t = useTranslate();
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
      if (done) Alert.alert(t('rescheduledTitle'), formatWhen(t, body.date, body.time));
      else if (failure && failure.error_code !== 'UNAUTHORIZED') Alert.alert(t('notConfirmed'), errorText(failure, t));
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
    <FormScreen
      scrollRef={scroll}
      footer={chosen && <ActionButton title={t('confirmNewTime')} onPress={() => void reschedule()} busy={busy} />}
    >
      <LoadState loading={loading} skeletons={2} error={loadError} empty={!data} emptyText="" onRetry={reload}>
        {data && (
          <Card>
            <PersonSummary name={data.doctor_name ?? '-'} lines={[data.department]} />
            <Divider />
            <SummaryRow label={t('currentDateAndTime')} value={formatWhen(t, data.date, data.time) || '-'} />
            {chosen && <SummaryRow label={t('newDateAndTime')} value={formatWhen(t, chosen.date, chosen.time)} />}
          </Card>
        )}
        {data?.can_reschedule && data.doctor_id ? (
          <>
            {error && !chosen && <Notice tone="danger" text={errorText(error, t)} />}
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
              <>
                <ReasonInput label={t('reasonForRescheduling')} value={reason} onChangeText={setReason} editable={!busy} />
                {error && <Notice tone="danger" text={errorText(error, t)} />}
              </>
            )}
          </>
        ) : (
          <Notice tone="danger" text={t(errorKey('CANNOT_RESCHEDULE'))} />
        )}
      </LoadState>
    </FormScreen>
  );
}
