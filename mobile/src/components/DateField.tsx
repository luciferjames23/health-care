import DateTimePicker from '@react-native-community/datetimepicker';
import { useState } from 'react';
import { Platform, Pressable, StyleSheet, Text, View } from 'react-native';

import { useAccount } from '../account/AccountContext';
import { formatDay } from '../formatDate';
import { toIsoDate } from '../patients/family';
import { ActionButton, colors } from './ui';

const OLDEST = new Date(1900, 0, 1); // the server's limit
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
  const { t } = useAccount();
  const [open, setOpen] = useState(false);
  const [year, month, day] = (value || FIRST_SHOWN).split('-').map(Number);
  const ios = Platform.OS === 'ios';

  return (
    <View style={styles.field}>
      <Pressable
        accessibilityRole="button"
        accessibilityLabel={value ? `${label}, ${formatDay(value)}` : label}
        accessibilityState={{ disabled }}
        disabled={disabled}
        onPress={() => setOpen(true)}
        style={styles.box}
      >
        <Text style={[styles.text, !value && styles.empty]}>{value ? formatDay(value) : t('chooseDate')}</Text>
      </Pressable>
      {open && (
        <>
          <DateTimePicker
            testID="date-picker"
            mode="date"
            display={ios ? 'spinner' : 'default'}
            themeVariant="light"
            startOnYearSelection
            value={new Date(year, month - 1, day)}
            minimumDate={OLDEST}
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
