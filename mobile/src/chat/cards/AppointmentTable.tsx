import { Pressable, StyleSheet, Text, View } from 'react-native';

import type { AppointmentTableCard, CardButton } from '../../api/types';
import { StatusBadge } from '../../appointments/StatusBadge';
import { colors } from '../../components/ui';
import { formatClock, formatDate } from '../../formatDate';
import { useTranslate } from '../../i18n/LanguageContext';
import { useTheme } from '../../ui';

interface AppointmentTableProps {
  card: AppointmentTableCard;
  disabled: boolean;
  onPress: (button: CardButton, bookingId: string) => void;
}

/** The appointments of one patient as a grid. Long names wrap inside their column. */
export function AppointmentTable({ card, disabled, onPress }: AppointmentTableProps) {
  const t = useTranslate();
  const { primary } = useTheme();
  const { columns } = card;
  return (
    <View style={styles.table}>
      <View style={styles.heading}>
        {!!card.patient_name && <Text style={styles.patient}>{card.patient_name}</Text>}
        <Text style={styles.title}>{card.title}</Text>
      </View>
      <View style={[styles.cells, styles.header]}>
        <Text style={[styles.when, styles.column]}>{columns.when}</Text>
        <Text style={[styles.doctor, styles.column]}>{columns.doctor}</Text>
        <Text style={[styles.department, styles.column]}>{columns.department}</Text>
        <Text style={[styles.status, styles.column]}>{columns.status}</Text>
      </View>
      {card.appointments.map((item) => (
        <View key={item.booking_id} style={styles.row}>
          <View style={styles.cells}>
            <View style={styles.when}>
              <Text style={[styles.text, styles.bold]}>{item.date ? formatDate(t, item.date, true) : '-'}</Text>
              {!!item.time && <Text style={[styles.text, styles.bold]}>{formatClock(t, item.time)}</Text>}
            </View>
            <Text style={[styles.doctor, styles.text]}>{item.doctor_name ?? '-'}</Text>
            <Text style={[styles.department, styles.text]}>{item.department ?? '-'}</Text>
            <View style={styles.status}>
              <StatusBadge small status={item.status} label={item.status_label} />
            </View>
          </View>
          <Text style={styles.booking}>{`${columns.booking_id}: ${item.booking_id}`}</Text>
          {!!item.buttons?.length && (
            <View style={styles.buttons}>
              {item.buttons.map((button) => (
                <Pressable
                  key={button.type}
                  accessibilityRole="button"
                  // The same button is on every row, so a screen reader also needs the appointment.
                  accessibilityLabel={`${button.title} ${item.booking_id}`}
                  accessibilityState={{ disabled }}
                  disabled={disabled}
                  onPress={() => onPress(button, item.booking_id)}
                  style={({ pressed }) => [styles.button, { borderColor: primary }, (pressed || disabled) && styles.dimmed]}
                >
                  <Text style={[styles.buttonText, { color: primary }]}>{button.title}</Text>
                </Pressable>
              ))}
            </View>
          )}
        </View>
      ))}
    </View>
  );
}

const styles = StyleSheet.create({
  table: {
    overflow: 'hidden',
    borderRadius: 12,
    borderWidth: 1,
    borderColor: colors.border,
    backgroundColor: colors.card,
  },
  heading: { padding: 10, gap: 2 },
  patient: { color: colors.text, fontSize: 17, fontWeight: '700' },
  title: { color: colors.muted, fontSize: 15, fontWeight: '600' },
  header: { padding: 8, borderTopWidth: 1, borderColor: colors.border, backgroundColor: colors.background },
  column: { color: colors.muted, fontSize: 12, fontWeight: '700' },
  row: { padding: 8, gap: 8, borderTopWidth: 1, borderColor: colors.border },
  cells: { flexDirection: 'row', alignItems: 'flex-start', gap: 6 },
  // The same widths in the header and in every row.
  when: { flex: 10 },
  doctor: { flex: 11 },
  department: { flex: 12 },
  status: { width: 76 },
  text: { color: colors.text, fontSize: 13 },
  bold: { fontWeight: '700' },
  booking: { color: colors.muted, fontSize: 12 },
  buttons: { flexDirection: 'row', flexWrap: 'wrap', gap: 8 },
  button: {
    flexGrow: 1,
    minHeight: 44,
    alignItems: 'center',
    justifyContent: 'center',
    paddingHorizontal: 12,
    borderRadius: 8,
    borderWidth: 1,
  },
  buttonText: { fontSize: 15, fontWeight: '600' },
  dimmed: { opacity: 0.6 },
});
