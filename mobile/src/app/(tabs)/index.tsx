import Ionicons from '@expo/vector-icons/Ionicons';
import { useRouter } from 'expo-router';
import { useState } from 'react';
import { RefreshControl, ScrollView, StyleSheet, Text, View } from 'react-native';

import { errorText } from '../../api/errors';
import type { Appointment } from '../../api/types';
import { useGet } from '../../api/useGet';
import { useRefreshOnReturn } from '../../api/useRefreshOnReturn';
import { useAppointmentChanges } from '../../appointments/ChangesContext';
import { useAuth } from '../../auth/AuthContext';
import { askAssistant } from '../../chat/question';
import { DEV_BUILD } from '../../config';
import { formatTime } from '../../formatDate';
import { Greeting } from '../../home/Greeting';
import { HomeHeader } from '../../home/HomeHeader';
import { HospitalCard } from '../../home/HospitalCard';
import { NextAppointment } from '../../home/NextAppointment';
import { QuickActions } from '../../home/QuickActions';
import { SearchBar } from '../../home/SearchBar';
import { useHospital } from '../../hospital/HospitalContext';
import { useTranslate } from '../../i18n/LanguageContext';
import { usePatients } from '../../patients/PatientContext';
import { Button, Card, DevLine, EmptyState, ErrorBanner, palette, space, tones, type, useTheme } from '../../ui';

// A reload often takes about 100 ms, too short to notice, so the spinner stays at least this long.
const SPINNER_MS = 600;

export default function HomeScreen() {
  const t = useTranslate();
  const router = useRouter();
  const { primary } = useTheme();
  const [refreshing, setRefreshing] = useState<'pull' | 'retry' | null>(null);
  const hospital = useHospital();
  const { patients, selected, reload: reloadPatients, error: patientsError } = usePatients();
  const { version } = useAppointmentChanges();
  const coming = useGet<Appointment[]>(selected && `/appointments?patient_id=${selected.id}&scope=upcoming`, version);
  useRefreshOnReturn(coming.refresh);

  // One banner for everything: without a connection all of it fails. Saved details of the hospital are good enough.
  const error = patientsError ?? coming.error ?? (hospital.config ? null : hospital.error);

  const refresh = async (by: 'pull' | 'retry') => {
    setRefreshing(by);
    try {
      await Promise.all([
        reloadPatients(),
        coming.refresh(),
        hospital.reload(),
        new Promise((resolve) => setTimeout(resolve, SPINNER_MS)),
      ]);
    } finally {
      setRefreshing(null);
    }
  };

  const search = (text: string) => {
    if (!selected) return;
    askAssistant({ patientId: selected.id, text });
    router.navigate('/chat');
  };

  return (
    <View style={styles.screen}>
      <HomeHeader />
      <ScrollView
        testID="home-scroll"
        contentContainerStyle={styles.container}
        keyboardShouldPersistTaps="handled"
        refreshControl={
          <RefreshControl refreshing={refreshing === 'pull'} onRefresh={() => refresh('pull')} colors={[primary]} tintColor={primary} />
        }
      >
        <Greeting />
        <Registered />
        {error && (
          <ErrorBanner text={errorText(error, t)} onRetry={() => void refresh('retry')} retrying={refreshing === 'retry'} />
        )}
        <SearchBar onSearch={search} disabled={!selected} />
        {patients?.length === 0 ? (
          <Card>
            <EmptyState icon="people-outline" text={t('noPatients')} />
          </Card>
        ) : (
          <NextAppointment
            loading={selected ? coming.loading : !patients && !patientsError}
            // The server sends the soonest first.
            appointment={coming.data && (coming.data[0] ?? null)}
          />
        )}
        <QuickActions patientId={selected?.id} />
        <HospitalCard />
        {__DEV__ && <PatientsDebug />}
      </ScrollView>
    </View>
  );
}

/** Once, after registering in the app. */
function Registered() {
  const { newPatientCode, clearNewPatientCode } = useAuth();
  const t = useTranslate();
  if (!newPatientCode) return null;
  return (
    <Card>
      <View accessibilityLiveRegion="polite" style={styles.registered}>
        <Ionicons name="checkmark-circle" color={tones.success.color} size={28} />
        <Text style={styles.registeredText}>{t('registered', { id: newPatientCode })}</Text>
      </View>
      <Button title={t('close')} onPress={clearNewPatientCode} variant="secondary" />
    </Card>
  );
}

/** Only for development: tries the request for the patients and shows how it went. */
function PatientsDebug() {
  const t = useTranslate();
  const { updatedAt, busy, error, debug, reload } = usePatients();
  return (
    <>
      <Button title={t('reloadPatients')} onPress={() => void reload()} loading={busy} variant="text" />
      {!busy && !error && updatedAt && <DevLine>{t('updatedAt', { time: formatTime(t, updatedAt) })}</DevLine>}
      {__DEV__ && (
        <DevLine>
          Last request: {debug ?? 'none'} | {updatedAt ? 'from server' : 'from login'} | Build {DEV_BUILD}
        </DevLine>
      )}
    </>
  );
}

// Every text has its own color: Android's default one turns white when the phone is in dark mode.
const styles = StyleSheet.create({
  screen: { flex: 1, backgroundColor: palette.background },
  container: { padding: space.l, paddingBottom: 2 * space.xxl, gap: space.m },
  registered: { flexDirection: 'row', alignItems: 'center', gap: space.m },
  registeredText: { ...type.strong, flex: 1, color: palette.text },
});
