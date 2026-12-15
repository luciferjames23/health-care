import { useRouter } from 'expo-router';
import { useState } from 'react';
import { ActivityIndicator, Button, StyleSheet, Text, TextInput, View } from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';

import { publicApi } from '../api/client';
import type { OtpRequestResult } from '../api/types';
import { cleanNumber, DEFAULT_COUNTRY_CODE, onlyDigits, phoneProblem } from '../auth/phone';
import { useSingleRequest } from '../auth/useSingleRequest';

export default function PhoneScreen() {
  const router = useRouter();
  const { busy, error, run } = useSingleRequest();
  const [countryCode, setCountryCode] = useState(DEFAULT_COUNTRY_CODE);
  const [number, setNumber] = useState('');
  const [problem, setProblem] = useState<string | null>(null);

  const sendCode = () => {
    const invalid = phoneProblem(number, countryCode);
    setProblem(invalid);
    if (invalid) return;
    const phone = `+${countryCode}${number}`;
    run(async () => {
      const { data } = await publicApi.post<OtpRequestResult>('/auth/otp/request', { phone });
      const now = Date.now();
      router.push({
        pathname: '/otp',
        params: {
          phone,
          expiresAt: String(now + data.expires_in * 1000),
          resendAt: String(now + data.resend_after * 1000),
        },
      });
    });
  };

  const message = problem ?? error?.message;

  return (
    <SafeAreaView style={styles.container}>
      <Text style={styles.title}>Sign in</Text>
      <Text>Enter the mobile number registered with the hospital.</Text>
      <View style={styles.row}>
        <Text style={styles.plus}>+</Text>
        <TextInput
          style={[styles.input, styles.code]}
          accessibilityLabel="Country code"
          keyboardType="number-pad"
          value={countryCode}
          onChangeText={(text) => setCountryCode(onlyDigits(text).slice(0, 3))}
          editable={!busy}
        />
        <TextInput
          style={[styles.input, styles.number]}
          accessibilityLabel="Mobile number"
          placeholder="Mobile number"
          keyboardType="number-pad"
          autoComplete="tel"
          textContentType="telephoneNumber"
          value={number}
          onChangeText={(text) => {
            setNumber(cleanNumber(text, countryCode));
            setProblem(null);
          }}
          editable={!busy}
        />
      </View>
      {message && <Text style={styles.error}>{message}</Text>}
      <Button title="Send code" onPress={sendCode} disabled={busy || !number} />
      {busy && <ActivityIndicator />}
    </SafeAreaView>
  );
}

const styles = StyleSheet.create({
  container: { flex: 1, justifyContent: 'center', padding: 24, gap: 12 },
  title: { fontSize: 26, fontWeight: '700' },
  row: { flexDirection: 'row', alignItems: 'center', gap: 8 },
  plus: { fontSize: 18 },
  input: { borderWidth: 1, borderColor: '#CBD5E1', borderRadius: 8, padding: 12, fontSize: 18 },
  code: { width: 64, textAlign: 'center' },
  number: { flex: 1 },
  error: { color: '#B91C1C' },
});
