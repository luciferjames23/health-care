import Ionicons from '@expo/vector-icons/Ionicons';
import { Tabs, useRouter } from 'expo-router';
import type { ComponentProps } from 'react';
import { Pressable, StyleSheet, Text, View, type ColorValue } from 'react-native';

import { AccountProvider } from '../../account/AccountContext';
import { AppointmentChangesProvider } from '../../appointments/ChangesContext';
import { PatientSwitcher } from '../../components/PatientSwitcher';
import { colors } from '../../components/ui';
import { EmergencyButton } from '../../hospital/EmergencyButton';
import { HospitalProvider } from '../../hospital/HospitalContext';
import { useTranslate } from '../../i18n/LanguageContext';
import { NotificationOpener, PushSetup } from '../../notifications/PushSetup';
import { PatientProvider } from '../../patients/PatientContext';

function tabIcon(name: ComponentProps<typeof Ionicons>['name']) {
  return function TabIcon({ color, size }: { color: unknown; size: number }) {
    return <Ionicons name={name} color={color as string} size={size} />;
  };
}

/** Shrinks a long word: the tab bar has no room for a second line. */
function tabLabel(text: string) {
  return function TabLabel({ color }: { color: ColorValue }) {
    return (
      <Text numberOfLines={1} adjustsFontSizeToFit minimumFontScale={0.7} style={[styles.tabLabel, { color }]}>
        {text}
      </Text>
    );
  };
}

function HomeHeaderRight() {
  const router = useRouter();
  const t = useTranslate();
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

export default function TabsLayout() {
  const t = useTranslate();
  return (
    <AccountProvider>
      <PatientProvider>
        <HospitalProvider>
          {/* Above the tabs, because the chat changes appointments too. */}
          <AppointmentChangesProvider>
            <View style={styles.screen}>
              <Tabs screenOptions={{ headerRight: () => <PatientSwitcher /> }}>
                <Tabs.Screen
                  name="index"
                  options={{
                    title: t('home'),
                    tabBarLabel: tabLabel(t('home')),
                    tabBarAccessibilityLabel: t('home'),
                    tabBarIcon: tabIcon('home-outline'),
                    headerRight: () => <HomeHeaderRight />,
                  }}
                />
                {/* This one and the next have their own header, with a back button. */}
                <Tabs.Screen
                  name="book"
                  options={{
                    title: t('book'),
                    tabBarLabel: tabLabel(t('book')),
                    tabBarAccessibilityLabel: t('book'),
                    tabBarIcon: tabIcon('add-circle-outline'),
                    headerShown: false,
                  }}
                />
                <Tabs.Screen
                  name="appointments"
                  options={{
                    title: t('myAppointments'),
                    tabBarLabel: tabLabel(t('tabAppointments')),
                    tabBarAccessibilityLabel: t('myAppointments'),
                    tabBarIcon: tabIcon('calendar-outline'),
                    headerShown: false,
                  }}
                />
                <Tabs.Screen
                  name="chat"
                  options={{
                    title: t('chat'),
                    tabBarLabel: tabLabel(t('chat')),
                    tabBarAccessibilityLabel: t('chat'),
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
            </View>
          </AppointmentChangesProvider>
        </HospitalProvider>
      </PatientProvider>
    </AccountProvider>
  );
}

const styles = StyleSheet.create({
  screen: { flex: 1 },
  tabLabel: { maxWidth: '100%', paddingHorizontal: 2, fontSize: 11, textAlign: 'center' },
  header: { flexDirection: 'row', alignItems: 'center' },
  help: { marginEnd: 8 },
  profile: { marginEnd: 12 },
});
