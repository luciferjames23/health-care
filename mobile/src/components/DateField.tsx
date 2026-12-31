import DateTimePicker from '@react-native-community/datetimepicker';
import { useState } from 'react';
import { Platform, Pressable, StyleSheet, Text, View } from 'react-native';

import { formatDay } from '../formatDate';
import { useLanguage } from '../i18n/LanguageContext';
import { oldestDate, toIsoDate } from '../patients/family';
import { palette, radius, space, TOUCH, type } from '../ui';
import { ActionButton } from './ui';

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
  field: { gap: space.s },
  box: {
    minHeight: TOUCH,
    justifyContent: 'center',
    paddingVertical: space.m,
    paddingHorizontal: space.l,
    borderWidth: 1.5,
    borderColor: palette.border,
    borderRadius: radius.m,
    backgroundColor: palette.card,
  },
  text: { ...type.body, color: palette.text },
  empty: { color: palette.placeholder },
});
