import { useState } from 'react';
import { Pressable, StyleSheet, Text, View } from 'react-native';

import { useGet } from '../api/useGet';
import { formatClock, formatDate } from '../formatDate';
import { useTranslate } from '../i18n/LanguageContext';
import { colors, LoadState } from './ui';

const DAYS = 14;

interface SlotPickerProps {
  doctorId: number | string;
  /** Loads the dates and times again when it changes. */
  version?: string;
  onTime: (date: string, time: string) => void;
  /** Another date was chosen, so an earlier chosen time no longer applies. */
  onDate?: () => void;
  /** Shown as chosen. */
  chosenTime?: string;
  disabled?: boolean;
}

/** The free dates of a doctor, and the free times on the chosen date. */
export function SlotPicker({ doctorId, version, onTime, onDate, chosenTime, disabled }: SlotPickerProps) {
  const t = useTranslate();
  const [picked, setPicked] = useState<string | null>(null);

  const path = `/doctors/${encodeURIComponent(doctorId)}`;
  // Without `from` the server starts at today in the hospital's timezone, which may not be the phone's.
  const dates = useGet<string[]>(`${path}/available-dates?days=${DAYS}`, version);
  const date = picked && dates.data?.includes(picked) ? picked : null;
  const slots = useGet<string[]>(date && `${path}/slots?date=${date}`, version);

  return (
    <>
      <Text style={styles.heading}>{t('chooseDate')}</Text>
      <LoadState
        loading={dates.loading}
        error={dates.error}
        empty={!dates.data?.length}
        emptyText={t('noFreeDates', { days: DAYS })}
        onRetry={dates.reload}
      >
        <View style={styles.grid}>
          {dates.data?.map((day) => (
            <Chip
              key={day}
              label={formatDate(t, day)}
              chosen={day === date}
              disabled={disabled}
              onPress={() => {
                setPicked(day);
                onDate?.();
              }}
            />
          ))}
        </View>
      </LoadState>

      {date && (
        <>
          <Text style={styles.heading}>{t('chooseTime')}</Text>
          <LoadState
            loading={slots.loading}
            error={slots.error}
            empty={!slots.data?.length}
            emptyText={t('noFreeTimes')}
            onRetry={slots.reload}
          >
            <View style={styles.grid}>
              {slots.data?.map((time) => (
                <Chip
                  key={time}
                  label={formatClock(t, time)}
                  chosen={time === chosenTime}
                  disabled={disabled}
                  onPress={() => onTime(date, time)}
                />
              ))}
            </View>
          </LoadState>
        </>
      )}
    </>
  );
}

interface ChipProps {
  label: string;
  chosen: boolean;
  disabled?: boolean;
  onPress: () => void;
}

export function Chip({ label, chosen, disabled = false, onPress }: ChipProps) {
  return (
    <Pressable
      accessibilityRole="button"
      accessibilityLabel={label}
      accessibilityState={{ selected: chosen, disabled }}
      disabled={disabled}
      onPress={onPress}
      style={({ pressed }) => [styles.chip, chosen && styles.chosen, (pressed || disabled) && styles.dimmed]}
    >
      <Text style={[styles.chipText, chosen && styles.chosenText]}>{label}</Text>
    </Pressable>
  );
}

const styles = StyleSheet.create({
  heading: { color: colors.text, fontSize: 16, fontWeight: '600', marginTop: 20, marginBottom: 10 },
  grid: { flexDirection: 'row', flexWrap: 'wrap', gap: 8 },
  chip: {
    maxWidth: '100%',
    paddingVertical: 12,
    paddingHorizontal: 14,
    borderRadius: 8,
    borderWidth: 1,
    borderColor: colors.primary,
    backgroundColor: colors.card,
  },
  chosen: { backgroundColor: colors.primary },
  dimmed: { opacity: 0.6 },
  chipText: { color: colors.primary, fontSize: 15, fontWeight: '600' },
  chosenText: { color: '#FFFFFF' },
});
