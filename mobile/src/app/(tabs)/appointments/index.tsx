import Ionicons from '@expo/vector-icons/Ionicons';
import { useLocalSearchParams, useRouter } from 'expo-router';
import { useRef, useState, type ComponentRef } from 'react';
import { Pressable, RefreshControl, ScrollView, StyleSheet, Text, View } from 'react-native';

import { errorText } from '../../../api/errors';
import type { Appointment } from '../../../api/types';
import { useGet } from '../../../api/useGet';
import { useRefreshOnReturn } from '../../../api/useRefreshOnReturn';
import { useAppointmentChanges } from '../../../appointments/ChangesContext';
import { StatusBadge } from '../../../appointments/StatusBadge';
import { PersonSummary } from '../../../components/PersonSummary';
import { Notice } from '../../../components/Notice';
import { LoadState } from '../../../components/ui';
import { formatWhen } from '../../../formatDate';
import { useTranslate } from '../../../i18n/LanguageContext';
import { usePatients } from '../../../patients/PatientContext';
import { palette, radius, shadow, space, TOUCH, type, useTheme } from '../../../ui';

type Scope = 'upcoming' | 'past';

// A refresh is often too fast to notice, so the spinner stays at least this long.
const SPINNER_MS = 600;

/** `booked` is the booking id when the user comes from a successful booking. */
type Params = { booked?: string };

export default function AppointmentsScreen() {
  const router = useRouter();
  const t = useTranslate();
  const { primary } = useTheme();
  const { booked } = useLocalSearchParams<Params>();
  const { patients, selected, reload: reloadPatients, error: patientsError } = usePatients();
  const { version } = useAppointmentChanges();
  const [scope, setScope] = useState<Scope>('upcoming');
  const [pulling, setPulling] = useState(false);

  // A new booking is in Upcoming, also when Past was open before.
  const [lastBooked, setLastBooked] = useState(booked);
  if (booked !== lastBooked) {
    setLastBooked(booked);
    setScope('upcoming');
  }

  const list = useGet<Appointment[]>(selected && `/appointments?patient_id=${selected.id}&scope=${scope}`, version);
  useRefreshOnReturn(list.refresh);

  const scroll = useRef<ComponentRef<typeof ScrollView>>(null);
  const scrolledTo = useRef<string | undefined>(undefined);
  const showBooked = (y: number) => {
    if (scrolledTo.current === booked) return;
    scrolledTo.current = booked;
    scroll.current?.scrollTo({ y: Math.max(0, y - 16), animated: true });
  };

  // When the server refuses the chosen patient, this phone's list of patients is out of date.
  const needsPatients = !selected || list.error?.error_code === 'FORBIDDEN_PATIENT';

  const pullToRefresh = async () => {
    setPulling(true);
    try {
      await Promise.all([
        needsPatients ? reloadPatients() : null,
        list.refresh(),
        new Promise((resolve) => setTimeout(resolve, SPINNER_MS)),
      ]);
    } finally {
      setPulling(false);
    }
  };

  const retry = () => {
    if (needsPatients) void reloadPatients();
    if (selected) list.reload();
  };

  return (
    <View style={styles.screen}>
      <View style={styles.segments}>
        {(['upcoming', 'past'] as const).map((item) => (
          <Pressable
            key={item}
            accessibilityRole="tab"
            accessibilityLabel={t(item)}
            accessibilityState={{ selected: item === scope }}
            onPress={() => setScope(item)}
            style={[styles.segment, item === scope && { backgroundColor: primary }]}
          >
            <Text maxFontSizeMultiplier={1.6} style={[styles.segmentText, item === scope && styles.segmentChosen]}>
              {t(item)}
            </Text>
          </Pressable>
        ))}
      </View>
      <ScrollView
        ref={scroll}
        testID="appointments-scroll"
        contentContainerStyle={styles.list}
        refreshControl={<RefreshControl refreshing={pulling} onRefresh={pullToRefresh} />}
      >
        {/* A refresh failed, but the earlier list is still there. */}
        {list.data && list.error && <Notice tone="danger" text={errorText(list.error, t)} />}
        <LoadState
          loading={selected ? list.loading : !patients && !patientsError}
          skeletons={3}
          error={!selected ? patientsError : list.data ? null : list.error}
          empty={!list.data?.length}
          emptyText={t(!selected ? 'noPatients' : scope === 'past' ? 'noPast' : 'noUpcoming')}
          emptyIcon="calendar-outline"
          emptyAction={
            selected && scope === 'upcoming'
              ? { title: t('bookAnAppointment'), onPress: () => router.navigate('/book') }
              : undefined
          }
          onRetry={retry}
        >
          {list.data?.map((item) => {
            const isNew = item.booking_id === booked;
            return (
              <AppointmentCard
                key={item.booking_id}
                appointment={item}
                withYear={scope === 'past'}
                highlighted={isNew}
                onLayout={isNew ? showBooked : undefined}
                onPress={() => router.push({ pathname: '/appointments/[id]', params: { id: item.booking_id } })}
              />
            );
          })}
        </LoadState>
      </ScrollView>
    </View>
  );
}

interface CardProps {
  appointment: Appointment;
  withYear: boolean;
  highlighted: boolean;
  onLayout?: (y: number) => void;
  onPress: () => void;
}

function AppointmentCard({ appointment, withYear, highlighted, onLayout, onPress }: CardProps) {
  const t = useTranslate();
  const { primary } = useTheme();
  const { booking_id, doctor_name, department, date, time, status } = appointment;
  return (
    <Pressable
      accessibilityRole="button"
      accessibilityHint={t('opensAppointment')}
      testID={`appointment-${booking_id}`}
      onLayout={onLayout && ((event) => onLayout(event.nativeEvent.layout.y))}
      onPress={onPress}
      style={({ pressed }) => [styles.card, highlighted && { borderColor: primary }, pressed && styles.pressed]}
    >
      <PersonSummary name={doctor_name ?? t('doctor')} lines={[department]} />
      <View style={styles.when}>
        <Ionicons name="time-outline" color={palette.muted} size={20} />
        <Text style={styles.whenText}>{formatWhen(t, date, time, withYear)}</Text>
      </View>
      <StatusBadge status={status} />
    </Pressable>
  );
}

const styles = StyleSheet.create({
  screen: { flex: 1 },
  segments: {
    flexDirection: 'row',
    flexWrap: 'wrap', // one below the other when the font is too large for both
    margin: space.l,
    marginBottom: 0,
    padding: space.xs,
    gap: space.xs,
    borderRadius: radius.l,
    backgroundColor: palette.divider,
  },
  segment: { flexGrow: 1, minWidth: '45%', minHeight: TOUCH, alignItems: 'center', justifyContent: 'center', padding: space.s, borderRadius: radius.m },
  segmentText: { ...type.strong, color: palette.muted, textAlign: 'center' },
  segmentChosen: { color: palette.onPrimary },
  list: { flexGrow: 1, padding: space.l, gap: space.m },
  card: {
    padding: space.l,
    gap: space.m,
    borderRadius: radius.l,
    borderWidth: 2,
    borderColor: palette.card,
    backgroundColor: palette.card,
    ...shadow,
  },
  pressed: { opacity: 0.6 },
  when: { flexDirection: 'row', alignItems: 'center', gap: space.s },
  whenText: { ...type.strong, flex: 1, color: palette.text },
});
