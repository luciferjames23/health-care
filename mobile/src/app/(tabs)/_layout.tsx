import Ionicons from '@expo/vector-icons/Ionicons';
import { Tabs, useRouter } from 'expo-router';
import type { ComponentProps } from 'react';
import { StyleSheet, Text, View, type ColorValue } from 'react-native';
import { useSafeAreaInsets } from 'react-native-safe-area-context';

import { AccountProvider } from '../../account/AccountContext';
import { AppointmentChangesProvider } from '../../appointments/ChangesContext';
import { PatientSwitcher } from '../../components/PatientSwitcher';
import { EmergencyButton } from '../../hospital/EmergencyButton';
import { HospitalProvider } from '../../hospital/HospitalContext';
import { useTranslate } from '../../i18n/LanguageContext';
import { NotificationOpener, PushSetup } from '../../notifications/PushSetup';
import { PatientProvider } from '../../patients/PatientContext';
import { headerOptions, IconButton, palette, space, useTheme } from '../../ui';

// Without the space below it that the phone keeps free.
const TAB_BAR = 62;

type TabIconName = 'home' | 'add-circle' | 'calendar' | 'chatbubble-ellipses';

/** Filled for the open tab, so that it does not depend on the colour alone. */
function tabIcon(name: TabIconName) {
  return function TabIcon({ color, focused }: { color: ColorValue; focused: boolean }) {
    const icon: ComponentProps<typeof Ionicons>['name'] = focused ? name : `${name}-outline`;
    return <Ionicons name={icon} color={color as string} size={26} />;
  };
}

/** Shrinks a long word: the tab bar has no room for a second line. */
function tabLabel(text: string) {
  return function TabLabel({ color, focused }: { color: ColorValue; focused: boolean }) {
    return (
      <Text
        numberOfLines={1}
        adjustsFontSizeToFit
        minimumFontScale={0.7}
        maxFontSizeMultiplier={1.3}
        style={[styles.tabLabel, focused && styles.tabLabelOpen, { color }]}
      >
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
      <IconButton icon="help-circle-outline" label={t('help')} onPress={() => router.navigate('/help')} />
      <IconButton icon="person-circle-outline" label={t('openProfile')} onPress={() => router.navigate('/profile')} />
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
  const { primary } = useTheme();
  const { bottom } = useSafeAreaInsets();
  return (
    <AccountProvider>
      <PatientProvider>
        <HospitalProvider>
          {/* Above the tabs, because the chat changes appointments too. */}
          <AppointmentChangesProvider>
            <View style={styles.screen}>
              <Tabs
                screenOptions={{
                  ...headerOptions,
                  headerRight: () => <PatientSwitcher />,
                  sceneStyle: { backgroundColor: palette.background },
                  tabBarActiveTintColor: primary,
                  tabBarInactiveTintColor: palette.muted,
                  tabBarStyle: { ...styles.tabBar, height: TAB_BAR + bottom },
                }}
              >
                <Tabs.Screen
                  name="index"
                  options={{
                    title: t('home'),
                    tabBarLabel: tabLabel(t('home')),
                    tabBarAccessibilityLabel: t('home'),
                    tabBarIcon: tabIcon('home'),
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
                    tabBarIcon: tabIcon('add-circle'),
                    headerShown: false,
                  }}
                />
                <Tabs.Screen
                  name="appointments"
                  options={{
                    title: t('myAppointments'),
                    tabBarLabel: tabLabel(t('tabAppointments')),
                    tabBarAccessibilityLabel: t('myAppointments'),
                    tabBarIcon: tabIcon('calendar'),
                    headerShown: false,
                  }}
                />
                <Tabs.Screen
                  name="chat"
                  options={{
                    title: t('chat'),
                    tabBarLabel: tabLabel(t('chat')),
                    tabBarAccessibilityLabel: t('chat'),
                    tabBarIcon: tabIcon('chatbubble-ellipses'),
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
  tabBar: { paddingTop: space.xs, borderTopColor: palette.divider, backgroundColor: palette.card },
  tabLabel: { maxWidth: '100%', paddingHorizontal: 2, fontSize: 12, fontWeight: '500', textAlign: 'center' },
  tabLabelOpen: { fontWeight: '700' },
  header: { flexShrink: 1, flexDirection: 'row', alignItems: 'center', gap: space.s, marginEnd: space.m },
});
