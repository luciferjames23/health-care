import { Redirect, useLocalSearchParams, useRouter } from 'expo-router';
import { ScrollView, StyleSheet, Text, View } from 'react-native';

import { SummaryRow } from '../../../components/CardParts';
import { ActionButton } from '../../../components/ui';
import { formatWhen } from '../../../formatDate';
import { useTranslate } from '../../../i18n/LanguageContext';
import { usePatients } from '../../../patients/PatientContext';
import { Card, IconBubble, palette, space, type } from '../../../ui';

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
  const t = useTranslate();
  const { patients, select } = usePatients();
  const { bookingId, patientId, patientName, doctorName, date, time } = useLocalSearchParams<Params>();
  if (!bookingId) return <Redirect href="/book" />;

  return (
    <ScrollView contentContainerStyle={styles.container}>
      <View style={styles.top}>
        <IconBubble name="checkmark" size={40} tone="success" />
        <Text accessibilityRole="header" maxFontSizeMultiplier={1.1} style={styles.title}>
          {t('appointmentBooked')}
        </Text>
      </View>
      <Card>
        <SummaryRow label={t('bookingNumber')} value={bookingId} />
        {!!patientName && <SummaryRow label={t('patient')} value={patientName} />}
        {!!doctorName && <SummaryRow label={t('doctor')} value={doctorName} />}
        <SummaryRow label={t('dateAndTime')} value={formatWhen(t, date, time)} />
      </Card>
      <ActionButton
        title={t('myAppointments')}
        onPress={() => {
          // The header may show another patient by now, and the list is for the patient in the header.
          const patient = patients?.find(({ id }) => id === Number(patientId));
          if (patient) select(patient);
          router.dismissTo('/book'); // the Book tab starts again next time
          router.dismissTo({ pathname: '/appointments', params: { booked: bookingId } });
        }}
      />
      <ActionButton title={t('bookAnother')} onPress={() => router.dismissTo('/book')} secondary />
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  container: { padding: space.l, gap: space.l },
  top: { alignItems: 'center', gap: space.m, paddingVertical: space.l },
  title: { ...type.title, color: palette.success, textAlign: 'center' },
});
