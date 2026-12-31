import { useState } from 'react';
import { StyleSheet, Text, useWindowDimensions, View } from 'react-native';

import type {
  AppointmentActionsCard,
  BookingConfirmedCard,
  CardAppointment,
  CardTap,
  ChatCard,
  ConfirmBookingCard,
  DoctorListCard,
  FileCard,
  RecordSummaryCard,
  SlotPickerCard,
} from '../../api/types';
import { StatusBadge } from '../../appointments/StatusBadge';
import { ReasonInput } from '../../components/ui';
import { formatAmount, formatClock, formatDate } from '../../formatDate';
import { useTranslate } from '../../i18n/LanguageContext';
import type { TextKey, Translate } from '../../i18n/strings';
import { yearsText } from '../../patients/family';
import { Avatar, Badge, Button, Card, Chip, palette, radius, space, type as text, useTheme } from '../../ui';
import { FileButton } from '../FileButton';
import { AppointmentTable } from './AppointmentTable';
import { BillingDetails } from './BillingDetails';
import { CardHeader, SummaryRow } from './CardParts';
import { ContactDetails } from './ContactDetails';

/** Sends an action from this card. `title` is shown as the user's message. */
type Choose = (type: string, title: string, payload?: CardTap['payload']) => void;

interface CardProps<T> {
  card: T;
  disabled: boolean;
  choose: Choose;
}

interface CardRendererProps {
  card: ChatCard;
  /** The card stays visible, but nothing can be chosen. Files can still be opened. */
  disabled: boolean;
  onTap: (tap: CardTap, title: string) => void;
}

export function CardRenderer({ card, disabled, onTap }: CardRendererProps) {
  const choose: Choose = (type, title, payload) =>
    onTap({ type, flow_id: card.flow_id, version: card.version, payload }, title);
  const shared = { disabled, choose };

  switch (card.type) {
    case 'doctor_list':
      return <DoctorList card={card} {...shared} />;
    case 'slot_picker':
      return <Slots card={card} {...shared} />;
    case 'confirm_booking':
      return <ConfirmBooking card={card} {...shared} />;
    case 'booking_confirmed':
      return <BookingConfirmed card={card} />;
    case 'appointment_table':
      if (!card.appointments?.length) return <Fallback textKey="noAppointmentsToShow" />;
      return (
        <AppointmentTable
          card={card}
          disabled={disabled}
          onPress={({ type, title }, booking_id) => choose(type, `${title}: ${booking_id}`, { booking_id })}
        />
      );
    case 'appointment_actions':
      return <AppointmentActions card={card} {...shared} />;
    case 'file':
      return <FileDetails card={card} />;
    case 'record_summary':
      return <RecordSummary card={card} />;
    case 'contact':
      return <ContactDetails card={card} />;
    case 'bill_table':
    case 'balance_summary':
    case 'payment_table':
    case 'insurance_status':
      return <BillingDetails card={card} />;
    default:
      // A newer server can send types that this version of the app does not know.
      return <Fallback textKey="cardNotKnown" />;
  }
}

/** Never show nothing: the text above would then promise something that is not there. */
function Fallback({ textKey }: { textKey: TextKey }) {
  const t = useTranslate();
  return (
    <Card>
      <CardHeader icon="information-circle-outline" title={t(textKey)} />
    </Card>
  );
}

const joined = (...parts: (string | false | null | undefined)[]) => parts.filter(Boolean).join(' · ');
const when = (t: Translate, date?: string, time?: string) =>
  joined(date && formatDate(t, date, true), time && formatClock(t, time).replace(/ /g, '\u00A0')); // not a new line before "am"

function DoctorList({ card, disabled, choose }: CardProps<DoctorListCard>) {
  const t = useTranslate();
  return (
    <View style={styles.list}>
      {card.doctors.map((doctor) => {
        const { department } = card;
        const other = doctor.specialization !== department && doctor.specialization;
        const lines = [
          joined(department, other),
          // On its own line: next to Urdu words it would change the order.
          doctor.qualification,
          joined(
            doctor.experience_years != null && yearsText(doctor.experience_years, t),
            doctor.consultation_fee != null && formatAmount(doctor.consultation_fee),
          ),
        ];
        return (
          <Card key={doctor.id}>
            <View style={styles.doctor}>
              <Avatar name={doctor.name} />
              <View style={styles.about}>
                <Text style={styles.title}>{doctor.name}</Text>
                {lines.map((line, index) => !!line && (
                  <Text key={index} style={styles.label}>
                    {line}
                  </Text>
                ))}
              </View>
            </View>
            {!!doctor.next_date && <Badge tone="success" label={t('nextFree', { date: formatDate(t, doctor.next_date) })} />}
            <Button
              title={t('select')}
              // The same button is on every card.
              accessibilityLabel={`${t('select')} ${doctor.name}`}
              disabled={disabled}
              onPress={() => choose('select_doctor', doctor.name, { doctor_id: doctor.id })}
            />
          </Card>
        );
      })}
    </View>
  );
}

/** From this font scale on, one chip less is in a row. */
const LARGE = 1.3;

interface GridChip {
  key: string;
  label: string;
  chosen?: boolean;
  onPress: () => void;
}

/** Chips of the same width, in straight columns. */
function ChipGrid({ chips, inRow, disabled }: { chips: GridChip[]; inRow: number; disabled: boolean }) {
  const { fontScale } = useWindowDimensions();
  const columns = fontScale > LARGE ? inRow - 1 : inRow;
  return (
    <View style={styles.grid}>
      {chips.map((chip) => (
        <View key={chip.key} style={[styles.cell, { width: `${100 / columns}%` }]}>
          <Chip label={chip.label} chosen={chip.chosen} disabled={disabled} onPress={chip.onPress} fill />
        </View>
      ))}
    </View>
  );
}

function Slots({ card, disabled, choose }: CardProps<SlotPickerCard>) {
  const t = useTranslate();
  const date = card.selected_date;
  return (
    <Card>
      <CardHeader icon="calendar-outline" title={card.doctor_name} />
      <Text style={styles.label}>{t('chooseDate')}</Text>
      <ChipGrid
        inRow={2}
        disabled={disabled}
        chips={card.dates.map((day) => ({
          key: day,
          label: formatDate(t, day),
          chosen: day === date,
          onPress: () => choose('select_date', formatDate(t, day), { date: day }),
        }))}
      />
      {date && (
        <>
          <Text style={styles.label}>{t('chooseTime')}</Text>
          <ChipGrid
            inRow={3}
            disabled={disabled}
            chips={card.slots.map((time) => ({
              key: time,
              label: formatClock(t, time),
              onPress: () => choose('select_slot', joined(formatDate(t, date), formatClock(t, time)), { date, time }),
            }))}
          />
        </>
      )}
    </Card>
  );
}

function PatientDetail({ card }: { card: ConfirmBookingCard | BookingConfirmedCard }) {
  const t = useTranslate();
  const { patient_name: name, patient_relationship: relationship } = card;
  return <SummaryRow label={t('patient')} value={relationship ? `${name} (${relationship})` : name} />;
}

/** The details of a booking, the same before and after confirming. */
function BookingDetails({ card }: { card: ConfirmBookingCard | BookingConfirmedCard }) {
  const t = useTranslate();
  return (
    <>
      <PatientDetail card={card} />
      <SummaryRow label={t('doctor')} value={card.doctor_name} />
      {!!card.department && <SummaryRow label={t('department')} value={card.department} />}
    </>
  );
}

function BookingNotes({ card }: { card: ConfirmBookingCard | BookingConfirmedCard }) {
  const t = useTranslate();
  return (
    <>
      {!!card.reason && <SummaryRow label={t('reason')} value={card.reason} />}
      {!!card.insurance && <SummaryRow label={t('insurance')} value={card.insurance} />}
    </>
  );
}

function ConfirmBooking({ card, disabled, choose }: CardProps<ConfirmBookingCard>) {
  const t = useTranslate();
  const [reason, setReason] = useState('');
  const rescheduling = card.mode === 'reschedule';
  const below = useWindowDimensions().fontScale > LARGE;
  return (
    <Card>
      {rescheduling ? (
        <>
          <PatientDetail card={card} />
          <View style={[styles.sides, below && styles.sidesBelow]}>
            <Side
              below={below}
              label={card.old_label ?? t('oldBooking')}
              lines={[card.old_date && formatDate(t, card.old_date, true), card.old_time && formatClock(t, card.old_time), card.old_doctor_name, card.old_department]}
            />
            <Side
              below={below}
              isNew
              label={card.new_label ?? t('newBooking')}
              lines={[formatDate(t, card.date, true), formatClock(t, card.time), card.doctor_name, card.department]}
            />
          </View>
        </>
      ) : (
        <>
          <BookingDetails card={card} />
          <SummaryRow label={t('dateAndTime')} value={when(t, card.date, card.time)} />
        </>
      )}
      {card.consultation_fee != null && <SummaryRow label={t('consultationFee')} value={formatAmount(card.consultation_fee)} />}
      <BookingNotes card={card} />
      {rescheduling && (
        <ReasonInput label={t('reasonForChange')} value={reason} onChangeText={setReason} editable={!disabled} />
      )}
      <Buttons
        buttons={card.buttons}
        disabled={disabled}
        onPress={(type, title) => choose(type, title, rescheduling ? { reason: reason.trim() || undefined } : undefined)}
      />
    </Card>
  );
}

interface SideProps {
  label: string;
  lines: (string | undefined)[];
  isNew?: boolean;
  /** Below the other one, and not next to it. */
  below: boolean;
}

/** The old or the new details of a change. */
function Side({ label, lines, isNew = false, below }: SideProps) {
  const { primary } = useTheme();
  return (
    <View style={[styles.side, below && styles.sideBelow, isNew && { borderColor: primary }]}>
      <Text style={styles.label}>{label}</Text>
      {lines.filter(Boolean).map((line, index) => (
        <Text key={index} style={styles.item}>
          {line}
        </Text>
      ))}
    </View>
  );
}

function BookingConfirmed({ card }: { card: BookingConfirmedCard }) {
  const t = useTranslate();
  return (
    <Card>
      <CardHeader icon="checkmark-circle" tone="success" title={card.title ?? t('statusConfirmed')} />
      <SummaryRow label={t('bookingNumber')} value={card.booking_id} />
      <BookingDetails card={card} />
      <SummaryRow label={t('dateAndTime')} value={when(t, card.date, card.time)} />
      <BookingNotes card={card} />
    </Card>
  );
}

function AppointmentActions({ card, disabled, choose }: CardProps<AppointmentActionsCard>) {
  const t = useTranslate();
  const item: CardAppointment = card.appointment;
  return (
    <Card>
      <StatusBadge status={item.status} label={item.status_label} />
      {!!item.patient_name && <SummaryRow label={t('patient')} value={item.patient_name} />}
      <SummaryRow label={t('doctor')} value={[item.doctor_name, item.department].filter(Boolean).join(', ')} />
      <SummaryRow label={t('dateAndTime')} value={when(t, item.date, item.time)} />
      <SummaryRow label={t('bookingNumber')} value={item.booking_id} />
      <Buttons
        buttons={card.buttons}
        disabled={disabled}
        onPress={(type, title) => choose(type, title, { booking_id: item.booking_id })}
      />
    </Card>
  );
}

function FileDetails({ card }: { card: FileCard }) {
  const t = useTranslate();
  return (
    <Card>
      {/* The button of a PDF has the date already. */}
      {!!card.date && card.media_type.startsWith('image/') && (
        <Text style={styles.label}>{formatDate(t, card.date, true)}</Text>
      )}
      {!!card.note && <Text style={styles.note}>{card.note}</Text>}
      <FileButton file={{ type: card.media_type, url: card.url, name: card.name }} date={card.date} />
    </Card>
  );
}

function RecordSummary({ card }: { card: RecordSummaryCard }) {
  const t = useTranslate();
  return (
    <Card>
      <CardHeader icon="document-text-outline" title={card.title} />
      {card.items.map((item, index) => (
        <View key={index}>
          <Text selectable style={styles.item}>
            {item.label}
          </Text>
          {!!(item.value || item.date) && (
            <Text selectable style={styles.label}>
              {joined(item.value, item.date && formatDate(t, item.date, true))}
            </Text>
          )}
        </View>
      ))}
      {!!card.note && <Text style={styles.label}>{card.note}</Text>}
    </Card>
  );
}

interface ButtonsProps {
  buttons: ConfirmBookingCard['buttons'];
  disabled: boolean;
  onPress: (type: string, title: string) => void;
}

/** The first button is the main one. */
function Buttons({ buttons, disabled, onPress }: ButtonsProps) {
  return buttons.map(({ type, title }, index) => (
    <Button
      key={type}
      title={title}
      variant={index > 0 ? 'secondary' : 'primary'}
      disabled={disabled}
      onPress={() => onPress(type, title)}
    />
  ));
}

const styles = StyleSheet.create({
  list: { gap: space.m },
  doctor: { flexDirection: 'row', alignItems: 'center', gap: space.m },
  about: { flex: 1 },
  title: { ...text.strong, color: palette.text, fontWeight: '700' },
  label: { ...text.small, color: palette.muted },
  note: { ...text.body, color: palette.text },
  item: { ...text.strong, color: palette.text },
  sides: { flexDirection: 'row', gap: space.s },
  sidesBelow: { flexDirection: 'column' },
  side: { flex: 1, gap: space.xs, padding: space.m, borderRadius: radius.m, borderWidth: 1, borderColor: palette.border },
  sideBelow: { flex: 0 },
  // The space between the chips is half in every cell.
  grid: { flexDirection: 'row', flexWrap: 'wrap', margin: -space.xs },
  cell: { padding: space.xs },
});
