import { Pressable, StyleSheet, Text, useWindowDimensions, View } from 'react-native';

import type { AppointmentTableCard, CardButton } from '../../api/types';
import { StatusBadge } from '../../appointments/StatusBadge';
import { colors } from '../../components/ui';
import { formatDate } from '../../formatDate';

/** From this width the five columns fit next to each other. */
const WIDE = 600;

interface AppointmentTableProps {
  card: AppointmentTableCard;
  disabled: boolean;
  onPress: (button: CardButton, bookingId: string) => void;
}

/** The appointments of one patient. On a narrow phone each row has two lines instead of five columns. */
export function AppointmentTable({ card, disabled, onPress }: AppointmentTableProps) {
  const wide = useWindowDimensions().width >= WIDE;
  const { columns } = card;
  return (
    <View style={styles.table}>
      <View style={styles.header}>
        {!!card.patient_name && <Text style={styles.patient}>{card.patient_name}</Text>}
        <Text style={styles.title}>{card.title}</Text>
      </View>
      {wide && (
        <View style={[styles.cells, styles.columns]}>
          {[columns.when, columns.doctor, columns.department, columns.status, columns.booking_id].map((name) => (
            <Text key={name} style={[styles.cell, styles.column]}>
              {name}
            </Text>
          ))}
        </View>
      )}
      {card.appointments.map((item) => {
        const when = [item.date && formatDate(item.date, true), item.time].filter(Boolean).join(' · ');
        const status = <StatusBadge status={item.status} label={item.status_label} />;
        return (
          <View key={item.booking_id} style={styles.row}>
            {wide ? (
              <View style={styles.cells}>
                <Text style={[styles.cell, styles.when]}>{when}</Text>
                <Text style={[styles.cell, styles.text]}>{item.doctor_name}</Text>
                <Text style={[styles.cell, styles.text]}>{item.department}</Text>
                <View style={styles.cell}>{status}</View>
                <Text style={[styles.cell, styles.muted]}>{item.booking_id}</Text>
              </View>
            ) : (
              <View style={styles.cells}>
                <View style={styles.left}>
                  <Text style={styles.when}>{when}</Text>
                  {!!item.doctor_name && <Text style={styles.text}>{item.doctor_name}</Text>}
                  {!!item.department && <Text style={styles.muted}>{item.department}</Text>}
                </View>
                <View style={styles.right}>
                  {status}
                  <Text style={styles.muted}>{item.booking_id}</Text>
                </View>
              </View>
            )}
            {item.buttons.length > 0 && (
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
                    style={({ pressed }) => [styles.button, (pressed || disabled) && styles.dimmed]}
                  >
                    <Text style={styles.buttonText}>{button.title}</Text>
                  </Pressable>
                ))}
              </View>
            )}
          </View>
        );
      })}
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
  header: { padding: 12, gap: 2 },
  patient: { color: colors.text, fontSize: 17, fontWeight: '700' },
  title: { color: colors.muted, fontSize: 15, fontWeight: '600' },
  columns: { paddingHorizontal: 12, paddingVertical: 8, backgroundColor: colors.background },
  column: { color: colors.muted, fontWeight: '600' },
  row: { padding: 12, gap: 10, borderTopWidth: 1, borderColor: colors.border },
  cells: { flexDirection: 'row', gap: 10 },
  cell: { flex: 1 },
  left: { flex: 1, gap: 2 },
  right: { alignItems: 'flex-end', gap: 4, maxWidth: '45%' },
  when: { color: colors.text, fontSize: 15, fontWeight: '700' },
  text: { color: colors.text, fontSize: 15 },
  muted: { color: colors.muted, fontSize: 13 },
  buttons: { flexDirection: 'row', flexWrap: 'wrap', gap: 8 },
  button: {
    flexGrow: 1,
    minHeight: 44,
    alignItems: 'center',
    justifyContent: 'center',
    paddingHorizontal: 12,
    borderRadius: 8,
    borderWidth: 1,
    borderColor: colors.primary,
  },
  buttonText: { color: colors.primary, fontSize: 15, fontWeight: '600' },
  dimmed: { opacity: 0.6 },
});
