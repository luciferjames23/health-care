import { useRouter } from 'expo-router';
import { useState } from 'react';
import { ActivityIndicator, KeyboardAvoidingView, ScrollView, StyleSheet, Text, TextInput, View } from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';

import { publicApi } from '../api/client';
import { errorText, notConfiguredKey } from '../api/errors';
import type { OtpRequestResult } from '../api/types';
import { useAuth } from '../auth/AuthContext';
import { cleanNumber, DEFAULT_COUNTRY_CODE, onlyDigits, phoneProblem } from '../auth/phone';
import { useSingleRequest } from '../auth/useSingleRequest';
import { ActionButton, colors } from '../components/ui';
import { API_BASE_URL, API_URL_STATUS, DEV_BUILD } from '../config';
import { useTranslate } from '../i18n/LanguageContext';
import type { TextKey } from '../i18n/strings';

export default function PhoneScreen() {
  const router = useRouter();
  const t = useTranslate();
  const { sessionExpired } = useAuth();
  const { busy, error, run, clearError } = useSingleRequest();
  const [countryCode, setCountryCode] = useState(DEFAULT_COUNTRY_CODE);
  const [number, setNumber] = useState('');
  const [problem, setProblem] = useState<TextKey | null>(null);

  const clearMessages = () => {
    setProblem(null);
    clearError();
  };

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

  const key = API_BASE_URL ? problem : notConfiguredKey();
  const message = key ? t(key) : error && errorText(error, t);

  return (
    <SafeAreaView style={styles.screen}>
      <KeyboardAvoidingView style={styles.screen} behavior="padding">
        <ScrollView contentContainerStyle={styles.container} keyboardShouldPersistTaps="handled">
          <Text style={styles.title}>{t('signIn')}</Text>
          {sessionExpired && <Text style={styles.error}>{t('sessionExpired')}</Text>}
          <Text style={styles.text}>{t('enterMobileNumber')}</Text>
          <View style={styles.row}>
            <Text style={styles.plus}>+</Text>
            <TextInput
              style={[styles.input, styles.code]}
              accessibilityLabel={t('countryCode')}
              keyboardType="number-pad"
              value={countryCode}
              onChangeText={(text) => {
                setCountryCode(onlyDigits(text).slice(0, 3));
                clearMessages();
              }}
              editable={!busy}
            />
            <TextInput
              style={[styles.input, styles.number]}
              accessibilityLabel={t('mobileNumber')}
              placeholder={t('mobileNumber')}
              placeholderTextColor="#6B7280"
              keyboardType="number-pad"
              autoComplete="tel"
              textContentType="telephoneNumber"
              value={number}
              onChangeText={(text) => {
                setNumber(cleanNumber(text, countryCode));
                clearMessages();
              }}
              editable={!busy}
            />
          </View>
          {message && <Text style={styles.error}>{message}</Text>}
          <ActionButton title={t('sendCode')} onPress={sendCode} disabled={busy || !number || !API_BASE_URL} />
          {__DEV__ && <Text style={styles.devNote}>API URL: {API_URL_STATUS} | Build {DEV_BUILD}</Text>}
          {busy && <ActivityIndicator />}
        </ScrollView>
      </KeyboardAvoidingView>
    </SafeAreaView>
  );
}

// Every text has its own color: Android's default one turns white when the phone is in dark mode.
const styles = StyleSheet.create({
  screen: { flex: 1, backgroundColor: colors.background },
  container: { flexGrow: 1, justifyContent: 'center', padding: 24, gap: 12 },
  title: { color: colors.text, fontSize: 26, fontWeight: '700' },
  text: { color: colors.text },
  row: { direction: 'ltr', flexDirection: 'row', alignItems: 'center', gap: 8 }, // a number is never turned around
  plus: { color: colors.text, fontSize: 18 },
  input: {
    borderWidth: 1,
    borderColor: '#6B7280',
    borderRadius: 8,
    padding: 12,
    backgroundColor: colors.card,
    color: colors.text,
    fontSize: 18,
  },
  code: { width: 64, textAlign: 'center' },
  number: { flex: 1 },
  error: { color: '#B91C1C' },
  devNote: { color: '#6B7280', fontSize: 12, textAlign: 'center' },
});
