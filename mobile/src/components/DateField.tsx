import DateTimePicker from '@react-native-community/datetimepicker';
import { useState } from 'react';
import { Platform, Pressable, StyleSheet, Text, View } from 'react-native';

import { formatDay } from '../formatDate';
import { useLanguage } from '../i18n/LanguageContext';
import { oldestDate, toIsoDate } from '../patients/family';
import { ActionButton, colors } from './ui';

const FIRST_SHOWN = '2000-01-01';

interface Props {
  label: string;
  /** YYYY-MM-DD, or empty. */
  value: string;
  onChange: (date: string) => void;
  disabled?: boolean;
}

/** A date that is not in the future. Android opens a dialog, iOS shows the wheels below the field. */
export function DateField({ label, value, onChange, disabled = false }: Props) {
  const { t, language } = useLanguage();
  const [open, setOpen] = useState(false);
  const [year, month, day] = (value || FIRST_SHOWN).split('-').map(Number);
  const ios = Platform.OS === 'ios';

  return (
    <View style={styles.field}>
      <Pressable
        accessibilityRole="button"
        accessibilityLabel={value ? `${label}, ${formatDay(t, value)}` : label}
        accessibilityState={{ disabled }}
        disabled={disabled}
        onPress={() => setOpen(true)}
        style={styles.box}
      >
        <Text style={[styles.text, !value && styles.empty]}>{value ? formatDay(t, value) : t('chooseDate')}</Text>
      </Pressable>
      {open && (
        <>
          <DateTimePicker
            testID="date-picker"
            mode="date"
            display={ios ? 'spinner' : 'default'}
            themeVariant="light"
            locale={language} // iOS only: the dialog of Android is in the language of the phone
            startOnYearSelection
            value={new Date(year, month - 1, day)}
            minimumDate={oldestDate()}
            maximumDate={new Date()}
            onValueChange={(_, date) => {
              if (!ios) setOpen(false);
              onChange(toIsoDate(date));
            }}
            onDismiss={() => setOpen(false)}
          />
          {ios && (
            <ActionButton
              title={t('done')}
              onPress={() => {
                if (!value) onChange(FIRST_SHOWN); // the wheels were not moved
                setOpen(false);
              }}
              secondary
            />
          )}
        </>
      )}
    </View>
  );
}

const styles = StyleSheet.create({
  field: { gap: 8 },
  box: { padding: 14, borderWidth: 1, borderColor: colors.border, borderRadius: 8, backgroundColor: colors.card },
  text: { color: colors.text, fontSize: 16 },
  empty: { color: '#6B7280' },
});
