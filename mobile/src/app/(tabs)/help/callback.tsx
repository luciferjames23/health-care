import { useRouter } from 'expo-router';
import { useEffect, useRef, useState } from 'react';
import { StyleSheet, View } from 'react-native';

import { useAccount } from '../../../account/AccountContext';
import { api } from '../../../api/client';
import { errorText } from '../../../api/errors';
import type { CallbackRequest, CallbackTime } from '../../../api/types';
import { useSingleRequest } from '../../../auth/useSingleRequest';
import { FormScreen } from '../../../components/FormScreen';
import { Notice } from '../../../components/Notice';
import { ActionButton, LoadState } from '../../../components/ui';
import type { TextKey } from '../../../i18n/strings';
import { usePatients } from '../../../patients/PatientContext';
import { Chip, Field, FormField, space } from '../../../ui';

const TIMES: { value: CallbackTime; label: TextKey }[] = [
  { value: 'NOW', label: 'timeNow' },
  { value: 'MORNING', label: 'timeMorning' },
  { value: 'AFTERNOON', label: 'timeAfternoon' },
  { value: 'EVENING', label: 'timeEvening' },
];

export default function RequestCallbackScreen() {
  const router = useRouter();
  const { t } = useAccount();
  const { patients, selected, reload, error: patientsError } = usePatients();
  const { busy, error, run } = useSingleRequest();
  const [chosen, setChosen] = useState<number | null>(null);
  const [time, setTime] = useState<CallbackTime>('NOW');
  const [note, setNote] = useState('');
  const patientId = chosen ?? selected?.id;

  // Leaving this screen does not stop a request that was already sent.
  const open = useRef(false);
  useEffect(() => {
    open.current = true;
    return () => {
      open.current = false;
    };
  }, []);

  const send = () =>
    run(async () => {
      if (!patientId) return;
      const body: CallbackRequest = { patient_id: patientId, preferred_time: time, note: note.trim() || undefined };
      await api.post('/callbacks', body);
      if (open.current) router.dismissTo({ pathname: '/help', params: { notice: 'callback' } });
    });

  return (
    <FormScreen
      footer={!!patients?.length && <ActionButton title={t('sendRequest')} onPress={() => void send()} busy={busy} />}
    >
      <LoadState
        loading={!patients && !patientsError}
        skeletons={2}
        error={patients ? null : patientsError}
        empty={!patients?.length}
        emptyText={t('noPatients')}
        emptyIcon="people-outline"
        onRetry={() => void reload()}
      >
        <Field label={t('whichPatient')}>
          <View style={styles.options}>
            {patients?.map(({ id, name }) => (
              <Chip key={id} label={name} chosen={id === patientId} disabled={busy} onPress={() => setChosen(id)} />
            ))}
          </View>
        </Field>
        <Field label={t('preferredTime')}>
          <View style={styles.options}>
            {TIMES.map(({ value, label }) => (
              <Chip key={value} label={t(label)} chosen={value === time} disabled={busy} onPress={() => setTime(value)} />
            ))}
          </View>
        </Field>
        <FormField
          label={t('shortNote')}
          optional
          multiline
          maxLength={200} // the server's limit
          value={note}
          onChangeText={setNote}
          editable={!busy}
        />
        <Notice text={t('noMedicalDetails')} />
        {error && (
          <Notice tone="danger" text={error.error_code === 'RATE_LIMITED' ? t('callbackLimit') : errorText(error, t)} />
        )}
      </LoadState>
    </FormScreen>
  );
}

const styles = StyleSheet.create({ options: { flexDirection: 'row', flexWrap: 'wrap', gap: space.s } });
