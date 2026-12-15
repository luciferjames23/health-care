import { Redirect, useLocalSearchParams } from 'expo-router';
import { useEffect, useState } from 'react';
import { ActivityIndicator, Button, Platform, ScrollView, StyleSheet, Text, TextInput } from 'react-native';

import { publicApi } from '../api/client';
import type { OtpRequestResult, OtpVerifyResult } from '../api/types';
import { useAuth } from '../auth/AuthContext';
import { onlyDigits } from '../auth/phone';
import { useSingleRequest } from '../auth/useSingleRequest';
import { getDeviceId } from '../storage/deviceId';

type Params = { phone?: string; expiresAt?: string; resendAt?: string };

export default function OtpScreen() {
  const { phone, expiresAt, resendAt } = useLocalSearchParams<Params>();
  // Opened without the phone step, e.g. through a link.
  if (!phone) return <Redirect href="/login" />;
  return <OtpForm phone={phone} firstExpiresAt={Number(expiresAt) || 0} firstResendAt={Number(resendAt) || 0} />;
}

function OtpForm({ phone, firstExpiresAt, firstResendAt }: { phone: string; firstExpiresAt: number; firstResendAt: number }) {
  const { signIn } = useAuth();
  const { busy, error, run } = useSingleRequest();
  const [otp, setOtp] = useState('');
  // Points in time rather than counters, so the countdown stays right while the app is in the background.
  const [expiresAt, setExpiresAt] = useState(firstExpiresAt);
  const [resendAt, setResendAt] = useState(firstResendAt);
  const [now, setNow] = useState(Date.now);

  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, []);

  const expiresIn = secondsUntil(expiresAt, now);
  const resendIn = secondsUntil(resendAt, now);

  const verify = () =>
    run(async () => {
      const device_id = await getDeviceId();
      const { data } = await publicApi.post<OtpVerifyResult>('/auth/otp/verify', { phone, otp, device_id });
      await signIn(data);
    });

  const resend = async () => {
    const failure = await run(async () => {
      const { data } = await publicApi.post<OtpRequestResult>('/auth/otp/request', { phone });
      const sentAt = Date.now();
      setOtp('');
      setNow(sentAt);
      setExpiresAt(sentAt + data.expires_in * 1000);
      setResendAt(sentAt + data.resend_after * 1000);
    });
    if (failure?.retryAfter) setResendAt(Date.now() + failure.retryAfter * 1000);
  };

  return (
    <ScrollView contentContainerStyle={styles.container} keyboardShouldPersistTaps="handled">
      <Text>Enter the 6-digit code sent on WhatsApp to {phone}.</Text>
      <TextInput
        style={styles.input}
        accessibilityLabel="6-digit code"
        placeholder="000000"
        keyboardType="number-pad"
        textContentType="oneTimeCode"
        autoComplete={Platform.OS === 'android' ? 'sms-otp' : 'one-time-code'}
        autoFocus
        value={otp}
        onChangeText={(text) => setOtp(onlyDigits(text).slice(0, 6))}
        editable={!busy}
      />
      <Text>{expiresIn > 0 ? `Code expires in ${formatTime(expiresIn)}` : 'This code has expired. Request a new one.'}</Text>
      {error && <Text style={styles.error}>{error.message}</Text>}
      <Button title="Verify" onPress={verify} disabled={busy || otp.length !== 6 || expiresIn === 0} />
      <Button
        title={resendIn > 0 ? `Resend code in ${resendIn}s` : 'Resend code'}
        onPress={resend}
        disabled={busy || resendIn > 0}
      />
      {busy && <ActivityIndicator />}
    </ScrollView>
  );
}

function secondsUntil(time: number, now: number): number {
  return Math.max(0, Math.ceil((time - now) / 1000));
}

function formatTime(seconds: number): string {
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}`;
}

const styles = StyleSheet.create({
  container: { padding: 24, gap: 12 },
  input: {
    borderWidth: 1,
    borderColor: '#CBD5E1',
    borderRadius: 8,
    padding: 12,
    fontSize: 24,
    letterSpacing: 8,
    textAlign: 'center',
  },
  error: { color: '#B91C1C' },
});
