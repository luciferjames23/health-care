import { useCallback, useEffect, useState } from 'react';
import { ActivityIndicator, Button, ScrollView, StyleSheet, Text, View } from 'react-native';

import { api } from '../../api/client';
import { toApiError } from '../../api/errors';
import type { HospitalConfig, Patient, PatientList } from '../../api/types';
import { useAuth } from '../../auth/AuthContext';
import { useSingleRequest } from '../../auth/useSingleRequest';

export default function HomeScreen() {
  const { signOut } = useAuth();
  const [config, setConfig] = useState<HospitalConfig | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [signingOut, setSigningOut] = useState(false);

  const load = useCallback(async () => {
    setError(null);
    try {
      setConfig((await api.get<HospitalConfig>('/hospital/config')).data);
    } catch (e) {
      setError(toApiError(e).message);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  return (
    <ScrollView contentContainerStyle={styles.container}>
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
          <Button title="Try again" onPress={load} />
        </>
      ) : (
        <ActivityIndicator size="large" />
      )}
      <Patients />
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

/** Shows the login response. After an app restart, or on Reload, it uses GET /patients. */
function Patients() {
  const { signedIn, loginPatients } = useAuth();
  const { busy, error, run } = useSingleRequest();
  const [loaded, setLoaded] = useState<Patient[] | null>(null);

  const reload = useCallback(
    () =>
      run(async () => {
        setLoaded((await api.get<PatientList>('/patients')).data.patients);
      }),
    [run],
  );

  useEffect(() => {
    if (signedIn && !loginPatients) reload();
  }, [signedIn, loginPatients, reload]);

  const patients = loaded ?? loginPatients;
  return (
    <>
      <Text style={styles.heading}>Patients {loaded ? '(from server)' : loginPatients ? '(from login)' : ''}</Text>
      {patients?.map((patient) => (
        <Text key={patient.id}>
          {patient.name} - {patient.relationship}
        </Text>
      ))}
      {patients?.length === 0 && <Text>No patients found.</Text>}
      {error && <Text style={styles.error}>{error.message}</Text>}
      <Button title={busy ? 'Loading...' : 'Reload patients'} onPress={reload} disabled={busy} />
    </>
  );
}

const styles = StyleSheet.create({
  container: { padding: 24, gap: 8 },
  title: { fontSize: 26, fontWeight: '700' },
  heading: { fontSize: 16, fontWeight: '600', marginTop: 16 },
  row: { flexDirection: 'row', alignItems: 'center', gap: 8 },
  swatch: { width: 28, height: 28, borderRadius: 6 },
  error: { color: '#B91C1C' },
  signOut: { marginTop: 32 },
});
