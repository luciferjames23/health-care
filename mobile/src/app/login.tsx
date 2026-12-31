import { useRouter } from 'expo-router';
import { useState } from 'react';
import { KeyboardAvoidingView, ScrollView, StyleSheet, Text, TextInput, View } from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';

import { publicApi } from '../api/client';
import { errorText, notConfiguredKey } from '../api/errors';
import type { OtpRequestResult } from '../api/types';
import { useAuth } from '../auth/AuthContext';
import { cleanNumber, DEFAULT_COUNTRY_CODE, onlyDigits, phoneProblem } from '../auth/phone';
import { useSingleRequest } from '../auth/useSingleRequest';
import { Notice } from '../components/Notice';
import { API_BASE_URL, API_URL_STATUS, DEV_BUILD } from '../config';
import { filled } from '../hospital/contact';
import { HospitalLogo } from '../hospital/HospitalLogo';
import { usePublicHospital } from '../hospital/usePublicHospital';
import { useTranslate } from '../i18n/LanguageContext';
import type { TextKey } from '../i18n/strings';
import { Button, DevLine, Field, palette, radius, space, TOUCH, type } from '../ui';

export default function PhoneScreen() {
  const router = useRouter();
  const t = useTranslate();
  const hospital = usePublicHospital();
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
          <View style={styles.brand}>
            <HospitalLogo url={filled(hospital?.logo_url)} name={hospital?.name} size={88} />
            {!!hospital && <Text style={styles.hospital}>{hospital.name}</Text>}
          </View>
          <View>
            <Text accessibilityRole="header" style={styles.title}>
              {t('signIn')}
            </Text>
            <Text style={styles.text}>{t('enterMobileNumber')}</Text>
          </View>
          {sessionExpired && <Notice text={t('sessionExpired')} />}
          <Field label={t('mobileNumber')} error={message}>
            <View style={styles.row}>
              <Text style={styles.plus}>+</Text>
              <TextInput
                style={[styles.input, styles.code]}
                accessibilityLabel={t('countryCode')}
                maxFontSizeMultiplier={1.4} // all ten digits stay visible
                keyboardType="number-pad"
                value={countryCode}
                onChangeText={(text) => {
                  setCountryCode(onlyDigits(text).slice(0, 3));
                  clearMessages();
                }}
                editable={!busy}
              />
              <TextInput
                style={[styles.input, styles.number, !!message && styles.invalid]}
                accessibilityLabel={t('mobileNumber')}
                maxFontSizeMultiplier={1.4}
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
          </Field>
          <Button title={t('sendCode')} onPress={sendCode} loading={busy} disabled={!number || !API_BASE_URL} />
          {__DEV__ && <DevLine>API URL: {API_URL_STATUS} | Build {DEV_BUILD}</DevLine>}
        </ScrollView>
      </KeyboardAvoidingView>
    </SafeAreaView>
  );
}

// Every text has its own color: Android's default one turns white when the phone is in dark mode.
const styles = StyleSheet.create({
  screen: { flex: 1, backgroundColor: palette.background },
  container: { flexGrow: 1, justifyContent: 'center', padding: space.xl, gap: space.xl },
  brand: { alignItems: 'center', gap: space.m },
  hospital: { ...type.heading, color: palette.text, textAlign: 'center' },
  title: { ...type.display, color: palette.text },
  text: { ...type.body, color: palette.muted },
  row: { direction: 'ltr', flexDirection: 'row', alignItems: 'center', gap: space.s }, // a number is never turned around
  plus: { ...type.heading, color: palette.text },
  input: {
    minHeight: TOUCH + space.s,
    paddingHorizontal: space.m,
    paddingVertical: space.m,
    borderWidth: 1.5,
    borderColor: palette.border,
    borderRadius: radius.m,
    backgroundColor: palette.card,
    color: palette.text,
    fontSize: 20,
  },
  code: { flex: 1, minWidth: 0, textAlign: 'center' },
  number: { flex: 3, minWidth: 0 },
  invalid: { borderColor: palette.danger },
});
