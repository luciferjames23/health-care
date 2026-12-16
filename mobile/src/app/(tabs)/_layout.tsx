import Ionicons from '@expo/vector-icons/Ionicons';
import { Tabs } from 'expo-router';
import type { ComponentProps } from 'react';

import { AppointmentChangesProvider } from '../../appointments/ChangesContext';
import { PatientSwitcher } from '../../components/PatientSwitcher';
import { PatientProvider } from '../../patients/PatientContext';

function tabIcon(name: ComponentProps<typeof Ionicons>['name']) {
  return function TabIcon({ color, size }: { color: unknown; size: number }) {
    return <Ionicons name={name} color={color as string} size={size} />;
  };
}

export default function TabsLayout() {
  return (
    <PatientProvider>
      {/* Above the tabs, because the chat changes appointments too. */}
      <AppointmentChangesProvider>
        <Tabs screenOptions={{ headerRight: () => <PatientSwitcher /> }}>
          <Tabs.Screen name="index" options={{ title: 'Home', tabBarIcon: tabIcon('home-outline') }} />
          {/* This one and the next have their own header, with a back button. */}
          <Tabs.Screen
            name="book"
            options={{ title: 'Book', tabBarIcon: tabIcon('add-circle-outline'), headerShown: false }}
          />
          <Tabs.Screen
            name="appointments"
            options={{ title: 'My Appointments', tabBarIcon: tabIcon('calendar-outline'), headerShown: false }}
          />
          <Tabs.Screen name="chat" options={{ title: 'Chat', tabBarIcon: tabIcon('chatbubble-ellipses-outline') }} />
        </Tabs>
      </AppointmentChangesProvider>
    </PatientProvider>
  );
}
