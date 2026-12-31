import { useState } from 'react';
import { StyleSheet, View } from 'react-native';

import { useGet } from '../api/useGet';
import { formatClock, formatDate } from '../formatDate';
import { useTranslate } from '../i18n/LanguageContext';
import { Chip, SectionTitle, space } from '../ui';
import { LoadState } from './ui';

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
      <SectionTitle>{t('chooseDate')}</SectionTitle>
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
          <SectionTitle>{t('chooseTime')}</SectionTitle>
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

const styles = StyleSheet.create({
  grid: { flexDirection: 'row', flexWrap: 'wrap', gap: space.s, marginTop: space.m, marginBottom: space.s },
});
