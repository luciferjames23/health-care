import Ionicons from '@expo/vector-icons/Ionicons';
import { Tabs, useRouter } from 'expo-router';
import type { ComponentProps, ReactNode } from 'react';
import { Pressable, StyleSheet, View } from 'react-native';

import { AccountProvider, useAccount } from '../../account/AccountContext';
import { AppointmentChangesProvider } from '../../appointments/ChangesContext';
import { PatientSwitcher } from '../../components/PatientSwitcher';
import { colors } from '../../components/ui';
import { EmergencyButton } from '../../hospital/EmergencyButton';
import { HospitalProvider } from '../../hospital/HospitalContext';
import { isRtl } from '../../i18n/strings';
import { NotificationOpener, PushSetup } from '../../notifications/PushSetup';
import { PatientProvider } from '../../patients/PatientContext';

function tabIcon(name: ComponentProps<typeof Ionicons>['name']) {
  return function TabIcon({ color, size }: { color: unknown; size: number }) {
    return <Ionicons name={name} color={color as string} size={size} />;
  };
}

function HomeHeaderRight() {
  const router = useRouter();
  const { t } = useAccount();
  return (
    <View style={styles.header}>
      <PatientSwitcher />
      <Pressable
        accessibilityRole="button"
        accessibilityLabel={t('help')}
        hitSlop={8}
        onPress={() => router.navigate('/help')}
        style={styles.help}
      >
        <Ionicons name="help-circle-outline" color={colors.primary} size={30} />
      </Pressable>
      <Pressable
        accessibilityRole="button"
        accessibilityLabel={t('openProfile')}
        hitSlop={8}
        onPress={() => router.navigate('/profile')}
        style={styles.profile}
      >
        <Ionicons name="person-circle-outline" color={colors.primary} size={30} />
      </Pressable>
    </View>
  );
}

function ChatHeaderRight() {
  return (
    <View style={styles.header}>
      <EmergencyButton small />
      <PatientSwitcher />
    </View>
  );
}

/**
 * Turns the screens around for right-to-left languages. A style and not I18nManager.forceRTL: that one needs
 * a restart, and stays on for the whole app, also for the next account and the sign-in screen.
 */
function Direction({ children }: { children: ReactNode }) {
  const { language } = useAccount();
  return (
    <View testID="direction" style={[styles.screen, { direction: isRtl(language) ? 'rtl' : 'ltr' }]}>
      {children}
    </View>
  );
}

export default function TabsLayout() {
  return (
    <AccountProvider>
      <PatientProvider>
        <HospitalProvider>
          {/* Above the tabs, because the chat changes appointments too. */}
          <AppointmentChangesProvider>
            <Direction>
              <Tabs screenOptions={{ headerRight: () => <PatientSwitcher /> }}>
                <Tabs.Screen
                  name="index"
                  options={{ title: 'Home', tabBarIcon: tabIcon('home-outline'), headerRight: () => <HomeHeaderRight /> }}
                />
                {/* This one and the next have their own header, with a back button. */}
                <Tabs.Screen
                  name="book"
                  options={{ title: 'Book', tabBarIcon: tabIcon('add-circle-outline'), headerShown: false }}
                />
                <Tabs.Screen
                  name="appointments"
                  options={{ title: 'My Appointments', tabBarIcon: tabIcon('calendar-outline'), headerShown: false }}
                />
                <Tabs.Screen
                  name="chat"
                  options={{
                    title: 'Chat',
                    tabBarIcon: tabIcon('chatbubble-ellipses-outline'),
                    headerRight: () => <ChatHeaderRight />,
                  }}
                />
                {/* Opened from the Home header, so without a button in the tab bar. */}
                <Tabs.Screen name="help" options={{ href: null, headerShown: false, popToTopOnBlur: true }} />
                <Tabs.Screen name="profile" options={{ href: null, headerShown: false, popToTopOnBlur: true }} />
              </Tabs>
              <PushSetup />
              <NotificationOpener />
            </Direction>
          </AppointmentChangesProvider>
        </HospitalProvider>
      </PatientProvider>
    </AccountProvider>
  );
}

const styles = StyleSheet.create({
  screen: { flex: 1 },
  header: { flexDirection: 'row', alignItems: 'center' },
  help: { marginEnd: 8 },
  profile: { marginEnd: 12 },
});
