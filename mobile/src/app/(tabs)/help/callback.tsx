import { useRouter } from 'expo-router';
import { useBottomTabBarHeight } from 'expo-router/js-tabs';
import { useEffect, useRef, useState } from 'react';
import { KeyboardAvoidingView, ScrollView, StyleSheet, Text, TextInput, View } from 'react-native';

import { useAccount } from '../../../account/AccountContext';
import { api } from '../../../api/client';
import { errorText } from '../../../api/errors';
import type { CallbackRequest, CallbackTime } from '../../../api/types';
import { useSingleRequest } from '../../../auth/useSingleRequest';
import { Chip } from '../../../components/SlotPicker';
import { ActionButton, colors, LoadState } from '../../../components/ui';
import type { TextKey } from '../../../i18n/strings';
import { usePatients } from '../../../patients/PatientContext';

const TIMES: { value: CallbackTime; label: TextKey }[] = [
  { value: 'NOW', label: 'timeNow' },
  { value: 'MORNING', label: 'timeMorning' },
  { value: 'AFTERNOON', label: 'timeAfternoon' },
  { value: 'EVENING', label: 'timeEvening' },
];
// About the height of the status bar and title bar above this screen.
const HEADER_SPACE = 100;
const PADDING = 16;

export default function RequestCallbackScreen() {
  const router = useRouter();
  const { t } = useAccount();
  const { patients, selected, reload, error: patientsError } = usePatients();
  const tabBarHeight = useBottomTabBarHeight(); // with the safe area below it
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
    <KeyboardAvoidingView style={styles.screen} behavior="padding" keyboardVerticalOffset={HEADER_SPACE}>
      <ScrollView
        contentContainerStyle={[styles.container, { paddingBottom: PADDING + tabBarHeight }]}
        keyboardShouldPersistTaps="handled"
      >
        <LoadState
          loading={!patients && !patientsError}
          error={patients ? null : patientsError}
          empty={!patients?.length}
          emptyText={t('noPatients')}
          onRetry={() => void reload()}
        >
          <Text style={styles.label}>{t('whichPatient')}</Text>
          <View style={styles.options}>
            {patients?.map(({ id, name }) => (
              <Chip key={id} label={name} chosen={id === patientId} disabled={busy} onPress={() => setChosen(id)} />
            ))}
          </View>
          <Text style={styles.label}>{t('preferredTime')}</Text>
          <View style={styles.options}>
            {TIMES.map(({ value, label }) => (
              <Chip
                key={value}
                label={t(label)}
                chosen={value === time}
                disabled={busy}
                onPress={() => setTime(value)}
              />
            ))}
          </View>
          <Text style={styles.label}>
            {t('shortNote')} {t('optional')}
          </Text>
          <TextInput
            style={styles.input}
            accessibilityLabel={t('shortNote')}
            multiline
            maxLength={200} // the server's limit
            value={note}
            onChangeText={setNote}
            editable={!busy}
          />
          <Text style={styles.warning}>{t('noMedicalDetails')}</Text>
          {error && (
            <Text accessibilityLiveRegion="polite" style={styles.error}>
              {error.error_code === 'RATE_LIMITED' ? t('callbackLimit') : errorText(error, t)}
            </Text>
          )}
          <ActionButton title={t('sendRequest')} onPress={() => void send()} busy={busy} />
        </LoadState>
      </ScrollView>
    </KeyboardAvoidingView>
  );
}

const styles = StyleSheet.create({
  screen: { flex: 1 },
  container: { padding: PADDING, gap: 12 },
  label: { color: colors.muted },
  options: { flexDirection: 'row', flexWrap: 'wrap', gap: 8 },
  input: {
    minHeight: 80,
    padding: 12,
    borderWidth: 1,
    borderColor: colors.border,
    borderRadius: 8,
    backgroundColor: colors.card,
    color: colors.text,
    fontSize: 16,
    textAlignVertical: 'top',
  },
  warning: { color: colors.text, fontWeight: '600' },
  error: { color: colors.error },
});
