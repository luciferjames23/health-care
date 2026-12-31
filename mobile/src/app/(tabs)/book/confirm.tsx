import { randomUUID } from 'expo-crypto';
import { Redirect, useLocalSearchParams, useRouter } from 'expo-router';
import { useEffect, useRef, useState } from 'react';
import { Alert } from 'react-native';

import { api } from '../../../api/client';
import { errorText } from '../../../api/errors';
import type { Appointment, AppointmentCreate, Patient } from '../../../api/types';
import { useSingleRequest } from '../../../auth/useSingleRequest';
import { SummaryRow } from '../../../components/CardParts';
import { PersonSummary } from '../../../components/PersonSummary';
import { FormScreen } from '../../../components/FormScreen';
import { Notice } from '../../../components/Notice';
import { ActionButton, ReasonInput } from '../../../components/ui';
import { formatClock, formatDate } from '../../../formatDate';
import { useTranslate } from '../../../i18n/LanguageContext';
import { usePatients } from '../../../patients/PatientContext';
import { Card, Divider } from '../../../ui';

type Params = { doctorId?: string; doctorName?: string; department?: string; date?: string; time?: string };

// The chosen time cannot be booked: go back and choose another one.
const CHOOSE_AGAIN = ['SLOT_TAKEN', 'SLOT_IN_PAST', 'DOCTOR_UNAVAILABLE'];
// The server may have saved the booking although no clear answer arrived.
const OUTCOME_UNKNOWN = ['NETWORK_ERROR', 'INTERNAL_ERROR', 'UNKNOWN'];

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
    <FormScreen
      footer={
        patient ? (
          <ActionButton title={t('confirmBooking')} onPress={() => void confirm()} busy={busy} />
        ) : (
          <ActionButton title={t('loadPatients')} onPress={() => void reload()} busy={loadingPatients} />
        )
      }
    >
      <Card>
        {!!doctorName && (
          <>
            <PersonSummary name={doctorName} lines={[department]} />
            <Divider />
          </>
        )}
        <SummaryRow label={t('patient')} value={patient?.name ?? t('notLoadedYet')} />
        <SummaryRow label={t('date')} value={formatDate(t, date)} />
        <SummaryRow label={t('time')} value={formatClock(t, time)} />
      </Card>
      <ReasonInput label={t('reasonForVisit')} value={reason} onChangeText={setReason} editable={!sent} />
      {error && <Notice tone="danger" text={errorText(error, t)} />}
      {error && sent && !busy && <Notice text={t('bookingUnclear')} />}
      {!patient && !loadingPatients && (
        <Notice
          tone="danger"
          text={patientsError ? errorText(patientsError, t) : t(patients ? 'noPatients' : 'patientsNotLoaded')}
        />
      )}
    </FormScreen>
  );
}
