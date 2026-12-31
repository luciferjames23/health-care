import { Stack } from 'expo-router';
import { StatusBar } from 'expo-status-bar';
import { ActivityIndicator, View } from 'react-native';

import { AuthProvider, useAuth } from '../auth/AuthContext';
import { Direction, LanguageProvider, useTranslate } from '../i18n/LanguageContext';
import { headerOptions, ThemeProvider } from '../ui';

function RootNavigator() {
  const { loading, signedIn } = useAuth();
  const t = useTranslate();
  if (loading) {
    return (
      <View style={{ flex: 1, justifyContent: 'center' }}>
        <ActivityIndicator size="large" />
      </View>
    );
  }
  return (
    <Stack screenOptions={{ ...headerOptions, headerShown: false }}>
      {/* redirectTo is needed: without it expo-router picks the fallback by its own route order,
          which is "otp" and not "login". */}
      <Stack.Protected guard={signedIn} redirectTo="login">
        <Stack.Screen name="(tabs)" />
      </Stack.Protected>
      <Stack.Protected guard={!signedIn} redirectTo="(tabs)">
        <Stack.Screen name="login" options={{ title: t('signIn') }} />
        <Stack.Screen name="otp" options={{ headerShown: true, title: t('enterCode'), headerBackTitle: t('back') }} />
        <Stack.Screen name="register" options={{ headerShown: true, title: t('welcome'), headerBackTitle: t('back') }} />
      </Stack.Protected>
    </Stack>
  );
}

export default function RootLayout() {
  return (
    <LanguageProvider>
      <ThemeProvider>
        <AuthProvider>
          <StatusBar style="dark" />
          <Direction>
            <RootNavigator />
          </Direction>
        </AuthProvider>
      </ThemeProvider>
    </LanguageProvider>
  );
}
