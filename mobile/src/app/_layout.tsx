import { Stack } from 'expo-router';
import { StatusBar } from 'expo-status-bar';
import { ActivityIndicator, View } from 'react-native';

import { useTranslate } from '../account/AccountContext';
import { AuthProvider, useAuth } from '../auth/AuthContext';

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
    <Stack screenOptions={{ headerShown: false }}>
      {/* redirectTo is needed: without it expo-router picks the fallback by its own route order,
          which is "otp" and not "login". */}
      <Stack.Protected guard={signedIn} redirectTo="login">
        <Stack.Screen name="(tabs)" />
      </Stack.Protected>
      <Stack.Protected guard={!signedIn} redirectTo="(tabs)">
        <Stack.Screen name="login" options={{ title: 'Sign in' }} />
        <Stack.Screen name="otp" options={{ headerShown: true, title: 'Enter code', headerBackTitle: 'Back' }} />
        <Stack.Screen name="register" options={{ headerShown: true, title: t('welcome'), headerBackTitle: 'Back' }} />
      </Stack.Protected>
    </Stack>
  );
}

export default function RootLayout() {
  return (
    <AuthProvider>
      <StatusBar style="dark" />
      <RootNavigator />
    </AuthProvider>
  );
}
