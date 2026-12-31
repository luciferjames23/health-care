import { useFocusEffect, useLocalSearchParams, useRouter } from 'expo-router';
import { useCallback, useEffect, useRef, useState, type ComponentRef } from 'react';
import { Pressable, RefreshControl, ScrollView, StyleSheet, Text, View } from 'react-native';

import { errorText } from '../../../api/errors';
import type { Appointment } from '../../../api/types';
import { useGet } from '../../../api/useGet';
import { useAppointmentChanges } from '../../../appointments/ChangesContext';
import { StatusBadge } from '../../../appointments/StatusBadge';
import { colors, LoadState } from '../../../components/ui';
import { formatWhen } from '../../../formatDate';
import { useTranslate } from '../../../i18n/LanguageContext';
import { usePatients } from '../../../patients/PatientContext';

type Scope = 'upcoming' | 'past';

// A refresh is often too fast to notice, so the spinner stays at least this long.
const SPINNER_MS = 600;

/** `booked` is the booking id when the user comes from a successful booking. */
type Params = { booked?: string };

export default function AppointmentsScreen() {
  const router = useRouter();
  const t = useTranslate();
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
            style={[styles.segment, item === scope && styles.chosen]}
          >
            <Text style={[styles.segmentText, item === scope && styles.chosenText]}>{t(item)}</Text>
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
        {list.data && list.error && <Text style={styles.error}>{errorText(list.error, t)}</Text>}
        <LoadState
          loading={selected ? list.loading : !patients && !patientsError}
          error={!selected ? patientsError : list.data ? null : list.error}
          empty={!list.data?.length}
          emptyText={t(!selected ? 'noPatients' : scope === 'past' ? 'noPast' : 'noUpcoming')}
          onRetry={retry}
        >
          {list.data?.map((item) => {
            const isNew = item.booking_id === booked;
            return (
              <Card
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

/** Refreshes when the user comes back to the screen. The first time, the screen loads by itself. */
function useRefreshOnReturn(refresh: () => Promise<void>) {
  const current = useRef(refresh);
  useEffect(() => {
    current.current = refresh;
  }, [refresh]);

  const opened = useRef(false);
  useFocusEffect(
    useCallback(() => {
      if (opened.current) void current.current();
      opened.current = true;
    }, []),
  );
}

interface CardProps {
  appointment: Appointment;
  withYear: boolean;
  highlighted: boolean;
  onLayout?: (y: number) => void;
  onPress: () => void;
}

function Card({ appointment, withYear, highlighted, onLayout, onPress }: CardProps) {
  const t = useTranslate();
  const { booking_id, doctor_name, department, date, time, status } = appointment;
  return (
    <Pressable
      accessibilityRole="button"
      accessibilityHint={t('opensAppointment')}
      testID={`appointment-${booking_id}`}
      onLayout={onLayout && ((event) => onLayout(event.nativeEvent.layout.y))}
      onPress={onPress}
      style={({ pressed }) => [styles.card, highlighted && styles.highlighted, pressed && styles.pressed]}
    >
      <Text style={styles.doctor}>{doctor_name ?? t('doctor')}</Text>
      {!!department && <Text style={styles.department}>{department}</Text>}
      <Text style={styles.when}>{formatWhen(t, date, time, withYear)}</Text>
      <StatusBadge status={status} />
    </Pressable>
  );
}

const styles = StyleSheet.create({
  screen: { flex: 1 },
  segments: {
    flexDirection: 'row',
    margin: 16,
    marginBottom: 0,
    borderRadius: 8,
    borderWidth: 1,
    borderColor: colors.primary,
    backgroundColor: colors.card,
    overflow: 'hidden',
  },
  segment: { flex: 1, alignItems: 'center', justifyContent: 'center', padding: 12 },
  chosen: { backgroundColor: colors.primary },
  segmentText: { color: colors.primary, fontSize: 15, fontWeight: '600', textAlign: 'center' },
  chosenText: { color: '#FFFFFF' },
  list: { flexGrow: 1, padding: 16, gap: 10 },
  error: { color: colors.error, textAlign: 'center' },
  card: {
    padding: 16,
    gap: 6,
    borderRadius: 8,
    borderWidth: 1,
    borderColor: colors.border,
    backgroundColor: colors.card,
  },
  highlighted: { borderColor: colors.primary, borderWidth: 2 },
  pressed: { opacity: 0.6 },
  doctor: { color: colors.text, fontSize: 16, fontWeight: '700' },
  department: { color: colors.muted },
  when: { color: colors.text, fontSize: 15 },
});
