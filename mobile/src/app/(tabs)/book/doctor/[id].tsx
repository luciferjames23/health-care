import { useLocalSearchParams, useRouter } from 'expo-router';
import { useState } from 'react';
import { Pressable, ScrollView, StyleSheet, Text, View } from 'react-native';

import { messageFor } from '../../../../api/errors';
import type { DoctorDetail } from '../../../../api/types';
import { useGet } from '../../../../api/useGet';
import { colors, LoadState } from '../../../../components/ui';
import { formatDate } from '../../../../formatDate';

const DAYS = 14;

/**
 * `rejected` is the error code when the confirm screen sent the user back to choose another time.
 * `attempt` then changes, which loads the dates and times again.
 */
type Params = { id: string; rejected?: string; attempt?: string };

export default function DoctorScreen() {
  const router = useRouter();
  const { id, rejected, attempt } = useLocalSearchParams<Params>();
  const [picked, setPicked] = useState<string | null>(null);
  // The rejection that was already answered by choosing another time.
  const [handled, setHandled] = useState<string | undefined>();

  const path = `/doctors/${encodeURIComponent(id)}`;
  const doctor = useGet<DoctorDetail>(path);
  // Without `from` the server starts at today in the hospital's timezone, which may not be the phone's.
  const dates = useGet<string[]>(`${path}/available-dates?days=${DAYS}`, attempt);
  const date = picked && dates.data?.includes(picked) ? picked : null;
  const slots = useGet<string[]>(date && `${path}/slots?date=${date}`, attempt);

  const choose = (time: string) => {
    if (!doctor.data || !date) return;
    setHandled(attempt);
    router.push({
      pathname: '/book/confirm',
      params: {
        doctorId: String(doctor.data.id),
        doctorName: doctor.data.name,
        department: doctor.data.department,
        date,
        time,
      },
    });
  };

  return (
    <ScrollView contentContainerStyle={styles.container}>
      <LoadState loading={doctor.loading} error={doctor.error} empty={!doctor.data} emptyText="" onRetry={doctor.reload}>
        {doctor.data && <DoctorCard doctor={doctor.data} />}
        {!!rejected && attempt !== handled && <Text style={styles.notice}>{messageFor(rejected)}</Text>}

        <Text style={styles.heading}>Choose a date</Text>
        <LoadState
          loading={dates.loading}
          error={dates.error}
          empty={!dates.data?.length}
          emptyText={`No free dates in the next ${DAYS} days.`}
          onRetry={dates.reload}
        >
          <View style={styles.grid}>
            {dates.data?.map((day) => (
              <Chip key={day} label={formatDate(day)} chosen={day === date} onPress={() => setPicked(day)} />
            ))}
          </View>
        </LoadState>

        {date && (
          <>
            <Text style={styles.heading}>Choose a time</Text>
            <LoadState
              loading={slots.loading}
              error={slots.error}
              empty={!slots.data?.length}
              emptyText="No slots on this date. Please choose another date."
              onRetry={slots.reload}
            >
              <View style={styles.grid}>
                {slots.data?.map((time) => (
                  <Chip key={time} label={time} onPress={() => choose(time)} />
                ))}
              </View>
            </LoadState>
          </>
        )}
      </LoadState>
    </ScrollView>
  );
}

function DoctorCard({ doctor }: { doctor: DoctorDetail }) {
  const lines = [
    doctor.department,
    [doctor.specialization, doctor.qualification].filter(Boolean).join(' · '),
    doctor.experience_years != null && `${doctor.experience_years} years of experience`,
    doctor.consultation_fee != null && `Consultation fee: ₹${doctor.consultation_fee}`,
  ].filter(Boolean);
  return (
    <View style={styles.card}>
      <Text style={styles.name}>{doctor.name}</Text>
      {lines.map((line, index) => (
        <Text key={index} style={styles.detail}>
          {line}
        </Text>
      ))}
    </View>
  );
}

function Chip({ label, chosen = false, onPress }: { label: string; chosen?: boolean; onPress: () => void }) {
  return (
    <Pressable
      accessibilityRole="button"
      accessibilityLabel={label}
      accessibilityState={{ selected: chosen }}
      onPress={onPress}
      style={({ pressed }) => [styles.chip, chosen && styles.chosen, pressed && styles.pressed]}
    >
      <Text style={[styles.chipText, chosen && styles.chosenText]}>{label}</Text>
    </Pressable>
  );
}

const styles = StyleSheet.create({
  container: { padding: 16 },
  card: { padding: 16, gap: 4, borderRadius: 8, backgroundColor: colors.card },
  name: { color: colors.text, fontSize: 18, fontWeight: '700' },
  detail: { color: colors.muted },
  notice: { color: colors.error, fontSize: 16, fontWeight: '600', marginTop: 16 },
  heading: { color: colors.text, fontSize: 16, fontWeight: '600', marginTop: 20, marginBottom: 10 },
  grid: { flexDirection: 'row', flexWrap: 'wrap', gap: 8 },
  chip: {
    paddingVertical: 12,
    paddingHorizontal: 14,
    borderRadius: 8,
    borderWidth: 1,
    borderColor: colors.primary,
    backgroundColor: colors.card,
  },
  chosen: { backgroundColor: colors.primary },
  pressed: { opacity: 0.6 },
  chipText: { color: colors.primary, fontSize: 15, fontWeight: '600' },
  chosenText: { color: '#FFFFFF' },
});
