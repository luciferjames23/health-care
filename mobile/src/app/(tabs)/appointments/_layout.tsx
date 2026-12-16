import { Stack } from 'expo-router';

import { AppointmentChangesProvider } from '../../../appointments/ChangesContext';
import { PatientSwitcher } from '../../../components/PatientSwitcher';
import { colors } from '../../../components/ui';

export default function AppointmentsLayout() {
  return (
    <AppointmentChangesProvider>
      <Stack screenOptions={{ contentStyle: { backgroundColor: colors.background } }}>
        {/* Only the list depends on the chosen patient; the other screens show one appointment. */}
        <Stack.Screen name="index" options={{ title: 'My Appointments', headerRight: () => <PatientSwitcher /> }} />
        <Stack.Screen name="[id]" options={{ title: 'Appointment' }} />
        <Stack.Screen name="reschedule/[id]" options={{ title: 'Reschedule' }} />
      </Stack>
    </AppointmentChangesProvider>
  );
}
