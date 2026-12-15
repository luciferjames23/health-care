import { isAxiosError } from 'axios';
import { useCallback, useEffect, useState } from 'react';
import { ActivityIndicator, Button, Pressable, RefreshControl, ScrollView, StyleSheet, Text, View } from 'react-native';

import { api } from '../../api/client';
import { toApiError } from '../../api/errors';
import type { HospitalConfig, Patient, PatientList } from '../../api/types';
import { useAuth } from '../../auth/AuthContext';
import { useSingleRequest } from '../../auth/useSingleRequest';
import { DEV_BUILD } from '../../config';

// A reload often takes about 100 ms, too short to notice, so the spinner stays at least this long.
const SPINNER_MS = 600;

export default function HomeScreen() {
  const { signOut } = useAuth();
  const patients = usePatients();
  const [pulling, setPulling] = useState(false);
  const [config, setConfig] = useState<HospitalConfig | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [signingOut, setSigningOut] = useState(false);

  const load = useCallback(
    () =>
      api
        .get<HospitalConfig>('/hospital/config')
        .then(({ data }) => {
          setConfig(data);
          setError(null);
        })
        .catch((e: unknown) => setError(toApiError(e).message)),
    [],
  );

  useEffect(() => {
    load();
  }, [load]);

  const retry = () => {
    setError(null); // shows the spinner again
    load();
  };

  const pullToRefresh = async () => {
    setPulling(true);
    try {
      await Promise.all([
        patients.reload(),
        config ? null : load(), // the hospital details failed to load earlier
        new Promise((resolve) => setTimeout(resolve, SPINNER_MS)),
      ]);
    } finally {
      setPulling(false);
    }
  };

  return (
    <ScrollView
      testID="home-scroll"
      contentContainerStyle={styles.container}
      refreshControl={<RefreshControl refreshing={pulling} onRefresh={pullToRefresh} />}
    >
      {config ? (
        <>
          <Text style={[styles.title, { color: config.primary_color }]}>{config.name}</Text>
          <View style={styles.row}>
            <View style={[styles.swatch, { backgroundColor: config.primary_color }]} />
            <Text>{config.primary_color}</Text>
          </View>
          <Text style={styles.heading}>Languages</Text>
          {config.languages.map((language) => (
            <Text key={language.code}>
              {language.name} ({language.code})
            </Text>
          ))}
        </>
      ) : error ? (
        <>
          <Text style={styles.error}>{error}</Text>
          <Button title="Try again" onPress={retry} />
        </>
      ) : (
        <ActivityIndicator size="large" />
      )}
      <Patients {...patients} />
      <View style={styles.signOut}>
        <Button
          title={signingOut ? 'Signing out...' : 'Sign out'}
          disabled={signingOut}
          onPress={() => {
            setSigningOut(true);
            signOut().finally(() => setSigningOut(false));
          }}
        />
      </View>
    </ScrollView>
  );
}

/** Starts with the login response. After an app restart, or on reload, it uses GET /patients. */
function usePatients() {
  const { signedIn, loginPatients } = useAuth();
  const { busy, error, run } = useSingleRequest();
  const [loaded, setLoaded] = useState<{ patients: Patient[]; at: Date } | null>(null);

  const [debug, setDebug] = useState<string | null>(null);

  // Never rejects: failures end up in `error`.
  const reload = useCallback(
    () =>
      run(async () => {
        const startedAt = Date.now();
        let status: number | string = 'no response';
        try {
          const response = await api.get<PatientList>('/patients');
          status = response.status;
          setLoaded({ patients: response.data.patients, at: new Date() });
        } catch (e) {
          if (isAxiosError(e) && e.response) status = e.response.status;
          throw e;
        } finally {
          setDebug(`${status}, ${Date.now() - startedAt} ms`);
        }
      }),
    [run],
  );

  useEffect(() => {
    if (signedIn && !loginPatients) reload();
  }, [signedIn, loginPatients, reload]);

  return { patients: loaded?.patients ?? loginPatients, updatedAt: loaded?.at, busy, error, debug, reload };
}

function Patients({ patients, updatedAt, busy, error, debug, reload }: ReturnType<typeof usePatients>) {
  const [lingering, setLingering] = useState(false);
  if (busy && !lingering) setLingering(true);
  useEffect(() => {
    if (busy) return;
    const timer = setTimeout(() => setLingering(false), SPINNER_MS);
    return () => clearTimeout(timer);
  }, [busy]);
  const spinning = busy || lingering;

  return (
    <>
      <Text style={styles.heading}>Patients {updatedAt ? '(from server)' : patients ? '(from login)' : ''}</Text>
      {patients?.map((patient) => (
        <Text key={patient.id}>
          {patient.name} - {patient.relationship}
        </Text>
      ))}
      {patients?.length === 0 && <Text>No patients found.</Text>}
      <Pressable
        accessibilityRole="button"
        accessibilityLabel="Reload patients"
        accessibilityState={{ disabled: busy, busy }}
        style={({ pressed }) => [styles.reload, (pressed || spinning) && styles.reloadDimmed]}
        onPress={() => void reload()}
        disabled={busy}
      >
        {spinning && <ActivityIndicator color="#FFFFFF" />}
        <Text style={styles.reloadText}>{spinning ? 'Loading...' : 'Reload patients'}</Text>
      </Pressable>
      {/* Hidden while spinning, so it visibly comes back after every reload. */}
      {spinning ? null : error ? (
        <Text style={[styles.status, styles.error]}>{error.message}</Text>
      ) : (
        updatedAt && <Text style={styles.status}>Updated {formatTime(updatedAt)}</Text>
      )}
      {__DEV__ && (
        <Text style={styles.debug}>
          Last request: {debug ?? 'none'} | Build {DEV_BUILD}
        </Text>
      )}
    </>
  );
}

function formatTime(time: Date): string {
  return [time.getHours(), time.getMinutes()].map((part) => String(part).padStart(2, '0')).join(':');
}

const styles = StyleSheet.create({
  container: { padding: 24, gap: 8 },
  title: { fontSize: 26, fontWeight: '700' },
  heading: { fontSize: 16, fontWeight: '600', marginTop: 16 },
  row: { flexDirection: 'row', alignItems: 'center', gap: 8 },
  swatch: { width: 28, height: 28, borderRadius: 6 },
  error: { color: '#B91C1C' },
  signOut: { marginTop: 32 },
  reload: {
    flexDirection: 'row',
    justifyContent: 'center',
    gap: 8,
    marginTop: 8,
    padding: 12,
    borderRadius: 8,
    backgroundColor: '#1D4ED8',
  },
  reloadDimmed: { opacity: 0.6 },
  reloadText: { color: '#FFFFFF', fontWeight: '600' },
  status: { textAlign: 'center' },
  debug: { textAlign: 'center', color: '#6B7280', fontSize: 12 },
});
