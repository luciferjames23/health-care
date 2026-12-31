import { StyleSheet, View } from 'react-native';

import type { AppointmentTableCard, CardButton } from '../../api/types';
import { CardHeader } from '../../components/CardParts';
import { formatClock, formatDate } from '../../formatDate';
import { useTranslate } from '../../i18n/LanguageContext';
import { Button, Card, space } from '../../ui';
import { DataTable } from './DataTable';

interface AppointmentTableProps {
  card: AppointmentTableCard;
  disabled: boolean;
  onPress: (button: CardButton, bookingId: string) => void;
}

/** The appointments of one patient, with the buttons of each below it. */
export function AppointmentTable({ card, disabled, onPress }: AppointmentTableProps) {
  const t = useTranslate();
  const { columns } = card;
  return (
    <Card>
      <CardHeader icon="calendar-outline" title={card.title} subtitle={card.patient_name} />
      <DataTable
        header={[columns.when, columns.doctor, columns.department, columns.status]}
        rows={card.appointments.map((item) => ({
          key: item.booking_id,
          cells: [
            [item.date ? formatDate(t, item.date, true) : '-', ...(item.time ? [formatClock(t, item.time)] : [])],
            item.doctor_name ?? '-',
            item.department ?? '-',
            { status: item.status, label: item.status_label },
          ],
          footer: `${columns.booking_id}: ${item.booking_id}`,
          buttons: !!item.buttons?.length && (
            <View style={styles.buttons}>
              {item.buttons.map((button) => (
                <View key={button.type} style={styles.button}>
                  <Button
                    title={button.title}
                    // The same button is on every row, so a screen reader also needs the appointment.
                    accessibilityLabel={`${button.title} ${item.booking_id}`}
                    variant="secondary"
                    disabled={disabled}
                    onPress={() => onPress(button, item.booking_id)}
                  />
                </View>
              ))}
            </View>
          ),
        }))}
      />
    </Card>
  );
}

const styles = StyleSheet.create({
  buttons: { flexDirection: 'row', flexWrap: 'wrap', gap: space.s },
  button: { flexGrow: 1, maxWidth: '100%' },
});
