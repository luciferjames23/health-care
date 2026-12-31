import Ionicons from '@expo/vector-icons/Ionicons';
import { useRouter } from 'expo-router';
import { Pressable, StyleSheet, Text, View } from 'react-native';

import type { Appointment } from '../api/types';
import { StatusBadge } from '../appointments/StatusBadge';
import { formatClock, formatDate, nearDay, timeUntil } from '../formatDate';
import { filled, openDialler, openMap, phoneNumber } from '../hospital/contact';
import { useHospital } from '../hospital/HospitalContext';
import { useTranslate } from '../i18n/LanguageContext';
import { usePatients } from '../patients/PatientContext';
import { Badge, Button, Card, EmptyState, palette, SectionTitle, SkeletonCard, space, type, useTheme } from '../ui';
import { useNow } from './useNow';

interface NextAppointmentProps {
  loading: boolean;
  /** Undefined when it could not be loaded, null when there is none. */
  appointment: Appointment | null | undefined;
}

export function NextAppointment({ loading, appointment }: NextAppointmentProps) {
  const t = useTranslate();
  const router = useRouter();
  if (!loading && appointment === undefined) return null; // the banner above says why
  return (
    <>
      <SectionTitle>{t('nextAppointment')}</SectionTitle>
      {loading ? (
        <SkeletonCard lines={4} />
      ) : appointment ? (
        <Details appointment={appointment} />
      ) : (
        <Card>
          <EmptyState
            icon="calendar-outline"
            text={t('noUpcoming')}
            action={{ title: t('bookAnAppointment'), onPress: () => router.navigate('/book') }}
          />
        </Card>
      )}
    </>
  );
}

function Details({ appointment }: { appointment: Appointment }) {
  const t = useTranslate();
  const router = useRouter();
  const { primary } = useTheme();
  const { config } = useHospital();
  const { selected } = usePatients();
  const now = useNow();
  const desk = phoneNumber(config?.support_phone);
  const map = filled(config?.map_url);
  const { booking_id: id, doctor_name, department, date, time, status, can_reschedule } = appointment;
  const day = date && nearDay(t, date, now);
  const until = date && time && timeUntil(t, date, time, now);
  return (
    <Card>
      <Pressable
        testID="next-appointment"
        accessibilityRole="button"
        accessibilityHint={t('opensAppointment')}
        // withAnchor: the list is below it, for the back button.
        onPress={() => router.navigate({ pathname: '/appointments/[id]', params: { id } }, { withAnchor: true })}
        style={({ pressed }) => [styles.details, pressed && styles.pressed]}
      >
        {selected && !selected.is_self && <Text style={styles.patient}>{t('forPatient', { name: selected.name })}</Text>}
        <View style={styles.badges}>
          {!!day && <Badge label={day} tone="info" />}
          {!!until && <Badge label={until} tone="warning" />}
          <StatusBadge status={status} />
        </View>
        <View style={styles.when}>
          {!!date && (
            <View style={styles.fact}>
              <Ionicons name="calendar-outline" color={primary} size={20} />
              <Text style={styles.strong}>{formatDate(t, date)}</Text>
            </View>
          )}
          {!!time && (
            <View style={styles.fact}>
              <Ionicons name="time-outline" color={primary} size={20} />
              <Text style={styles.strong}>{formatClock(t, time)}</Text>
            </View>
          )}
        </View>
        <Text style={styles.doctor}>{doctor_name ?? t('doctor')}</Text>
        {!!department && <Text style={styles.department}>{department}</Text>}
      </Pressable>
      {(can_reschedule || map || desk) && (
        <View style={styles.buttons}>
          {can_reschedule && (
            <View style={styles.button}>
              <Button
                title={t('reschedule')}
                icon="calendar-outline"
                variant="secondary"
                onPress={() =>
                  router.navigate({ pathname: '/appointments/reschedule/[id]', params: { id } }, { withAnchor: true })
                }
              />
            </View>
          )}
          {map && (
            <View style={styles.button}>
              <Button title={t('directions')} icon="navigate-outline" variant="secondary" onPress={() => void openMap(map, t)} />
            </View>
          )}
          {desk && (
            <View style={styles.button}>
              <Button title={t('call')} icon="call-outline" variant="secondary" onPress={() => void openDialler(desk, t)} />
            </View>
          )}
        </View>
      )}
    </Card>
  );
}

const styles = StyleSheet.create({
  details: { gap: space.xs },
  pressed: { opacity: 0.6 },
  patient: { ...type.small, color: palette.muted, fontWeight: '600' },
  badges: { flexDirection: 'row', flexWrap: 'wrap', gap: space.s },
  when: { flexDirection: 'row', flexWrap: 'wrap', columnGap: space.l, rowGap: space.xs },
  fact: { flexDirection: 'row', alignItems: 'center', gap: space.s },
  strong: { ...type.strong, color: palette.text },
  doctor: { ...type.heading, marginTop: space.xs, color: palette.text },
  department: { ...type.body, color: palette.muted },
  // Next to each other, or below each other when the words are long.
  buttons: { flexDirection: 'row', flexWrap: 'wrap', gap: space.s },
  button: { flexGrow: 1, minWidth: 130, maxWidth: '100%' },
});
