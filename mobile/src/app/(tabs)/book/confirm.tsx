import { randomUUID } from 'expo-crypto';
import { Redirect, useLocalSearchParams, useRouter } from 'expo-router';
import { useEffect, useRef, useState } from 'react';
import { Alert, KeyboardAvoidingView, ScrollView, StyleSheet, Text, View } from 'react-native';

import { api } from '../../../api/client';
import { errorText } from '../../../api/errors';
import type { Appointment, AppointmentCreate, Patient } from '../../../api/types';
import { useSingleRequest } from '../../../auth/useSingleRequest';
import { ActionButton, colors, Detail, ReasonInput } from '../../../components/ui';
import { formatClock, formatDate } from '../../../formatDate';
import { useTranslate } from '../../../i18n/LanguageContext';
import { usePatients } from '../../../patients/PatientContext';

type Params = { doctorId?: string; doctorName?: string; department?: string; date?: string; time?: string };

// The chosen time cannot be booked: go back and choose another one.
const CHOOSE_AGAIN = ['SLOT_TAKEN', 'SLOT_IN_PAST', 'DOCTOR_UNAVAILABLE'];
// The server may have saved the booking although no clear answer arrived.
const OUTCOME_UNKNOWN = ['NETWORK_ERROR', 'INTERNAL_ERROR', 'UNKNOWN'];

// About the height of the status bar and title bar above this screen.
const HEADER_SPACE = 100;

export default function ConfirmScreen() {
  const { doctorId, doctorName, department, date, time } = useLocalSearchParams<Params>();
  // Opened without the earlier steps, e.g. through a link.
  if (!Number(doctorId) || !date || !time) return <Redirect href="/book" />;
  return (
    <ConfirmForm doctorId={Number(doctorId)} doctorName={doctorName} department={department} date={date} time={time} />
  );
}

interface ConfirmFormProps {
  doctorId: number;
  doctorName?: string;
  department?: string;
  date: string;
  time: string;
}

function ConfirmForm({ doctorId, doctorName, department, date, time }: ConfirmFormProps) {
  const router = useRouter();
  const t = useTranslate();
  const { patients, selected, reload, busy: loadingPatients, error: patientsError } = usePatients();
  const { busy, error, run } = useSingleRequest();
  // One key for as long as this screen is open: the server answers a repeated key with the first booking.
  const [idempotencyKey] = useState(() => randomUUID());
  const [reason, setReason] = useState('');
  // A request that was sent and may have been booked. A retry must repeat exactly this one, because the
  // server refuses a known key with other details. So patient and reason stay fixed until the outcome is clear.
  const [sent, setSent] = useState<{ patient: Patient; body: AppointmentCreate } | null>(null);
  const patient = sent?.patient ?? selected;

  // Leaving this screen does not stop a request that was already sent.
  const open = useRef(false);
  useEffect(() => {
    open.current = true;
    return () => {
      open.current = false;
    };
  }, []);

  const confirm = async () => {
    if (!patient) return;
    const body = sent?.body ?? {
      patient_id: patient.id,
      doctor_id: doctorId,
      date,
      time,
      reason: reason.trim() || undefined,
      idempotency_key: idempotencyKey,
    };
    setSent({ patient, body });

    const failure = await run(async () => {
      const { data } = await api.post<Appointment>('/appointments', body);
      // Back must not return to this form, so the success screen goes directly above the first screen.
      router.dismissTo('/book');
      router.push({
        pathname: '/book/success',
        params: {
          bookingId: data.booking_id,
          patientId: String(data.patient_id),
          patientName: data.patient_name,
          doctorName: data.doctor_name ?? doctorName ?? '',
          date: data.date ?? date,
          time: data.time ?? time,
        },
      });
    });
    if (!failure) return;
    if (OUTCOME_UNKNOWN.includes(failure.error_code)) {
      if (!open.current) {
        Alert.alert(t('bookingNotConfirmed'), t('askBeforeBooking'));
      }
      return;
    }

    setSent(null);
    if (CHOOSE_AGAIN.includes(failure.error_code)) {
      router.dismissTo({
        pathname: '/book/doctor/[id]',
        params: { id: String(doctorId), rejected: failure.error_code, attempt: String(Date.now()) },
      });
    } else if (failure.error_code === 'FORBIDDEN_PATIENT') {
      void reload(); // the list on this phone is out of date
    }
    // For these, another screen opens and explains what happened.
    const explained = [...CHOOSE_AGAIN, 'UNAUTHORIZED'].includes(failure.error_code);
    if (!open.current && !explained) Alert.alert(t('notBooked'), errorText(failure, t));
  };

  return (
    <KeyboardAvoidingView style={styles.screen} behavior="padding" keyboardVerticalOffset={HEADER_SPACE}>
      <ScrollView contentContainerStyle={styles.container} keyboardShouldPersistTaps="handled">
        <View style={styles.card}>
          <Detail label={t('patient')} value={patient?.name ?? t('notLoadedYet')} />
          <Detail label={t('doctor')} value={[doctorName, department].filter(Boolean).join(', ')} />
          <Detail label={t('date')} value={formatDate(t, date)} />
          <Detail label={t('time')} value={formatClock(t, time)} />
        </View>
        <ReasonInput label={t('reasonForVisit')} value={reason} onChangeText={setReason} editable={!sent} />
        {error && <Text style={styles.error}>{errorText(error, t)}</Text>}
        {error && sent && !busy && (
          <Text style={styles.hint}>
            {t('bookingUnclear')}
          </Text>
        )}
        {patient ? (
          <ActionButton title={t('confirmBooking')} onPress={() => void confirm()} busy={busy} />
        ) : (
          <>
            {!loadingPatients && (
              <Text style={styles.error}>
                {patientsError ? errorText(patientsError, t) : t(patients ? 'noPatients' : 'patientsNotLoaded')}
              </Text>
            )}
            <ActionButton title={t('loadPatients')} onPress={() => void reload()} busy={loadingPatients} />
          </>
        )}
      </ScrollView>
    </KeyboardAvoidingView>
  );
}

const styles = StyleSheet.create({
  screen: { flex: 1 },
  container: { padding: 16, gap: 12 },
  card: { padding: 16, gap: 12, borderRadius: 8, backgroundColor: colors.card },
  error: { color: colors.error, fontSize: 16 },
  hint: { color: colors.muted },
});
