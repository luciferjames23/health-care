import { Redirect, useLocalSearchParams, useRouter } from 'expo-router';
import { ScrollView, StyleSheet, Text } from 'react-native';

import { ActionButton, colors } from '../../../components/ui';
import { formatDate } from '../../../formatDate';
import { usePatients } from '../../../patients/PatientContext';

type Params = {
  bookingId?: string;
  patientId?: string;
  patientName?: string;
  doctorName?: string;
  date?: string;
  time?: string;
};

export default function SuccessScreen() {
  const router = useRouter();
  const { patients, select } = usePatients();
  const { bookingId, patientId, patientName, doctorName, date, time } = useLocalSearchParams<Params>();
  if (!bookingId) return <Redirect href="/book" />;

  return (
    <ScrollView contentContainerStyle={styles.container}>
      <Text style={styles.title}>Appointment booked</Text>
      <Text style={styles.booking}>{bookingId}</Text>
      {!!patientName && <Text style={styles.text}>{patientName}</Text>}
      {!!doctorName && <Text style={styles.text}>{doctorName}</Text>}
      <Text style={styles.text}>{`${formatDate(date ?? '')}, ${time ?? ''}`}</Text>
      <ActionButton
        title="My Appointments"
        onPress={() => {
          // The header may show another patient by now, and the list is for the patient in the header.
          const patient = patients?.find(({ id }) => id === Number(patientId));
          if (patient) select(patient);
          router.dismissTo('/book'); // the Book tab starts again next time
          router.dismissTo({ pathname: '/appointments', params: { booked: bookingId } });
        }}
      />
      <ActionButton title="Book another" onPress={() => router.dismissTo('/book')} secondary />
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  container: { padding: 24, gap: 12 },
  title: { color: '#15803D', fontSize: 22, fontWeight: '700' },
  booking: { color: colors.text, fontSize: 20, fontWeight: '700' },
  text: { color: colors.text, fontSize: 16 },
});
