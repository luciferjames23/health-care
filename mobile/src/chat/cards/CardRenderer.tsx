import { useState } from 'react';
import { StyleSheet, Text, View } from 'react-native';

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
import { Chip } from '../../components/SlotPicker';
import { ActionButton, colors, Detail, ReasonInput, Row } from '../../components/ui';
import { formatDate } from '../../formatDate';
import { FileButton } from '../FileButton';
import { AppointmentTable } from './AppointmentTable';
import { BillingDetails } from './BillingDetails';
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
      if (!card.appointments?.length) return <Fallback text="No appointments to show" />;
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
      return <Fallback text="This part of the answer cannot be shown. Please update or reload the app." />;
  }
}

/** Never show nothing: the text above would then promise something that is not there. */
function Fallback({ text }: { text: string }) {
  return (
    <View style={styles.card}>
      <Text style={styles.label}>{text}</Text>
    </View>
  );
}

const joined = (...parts: (string | false | null | undefined)[]) => parts.filter(Boolean).join(' · ');
const when = (date?: string, time?: string) => joined(date && formatDate(date, true), time);

function DoctorList({ card, disabled, choose }: CardProps<DoctorListCard>) {
  return (
    <View style={styles.list}>
      {!!card.department && <Text style={styles.title}>{card.department}</Text>}
      {card.doctors.map((doctor) => (
        <Row
          key={doctor.id}
          title={doctor.name}
          subtitle={[
            joined(doctor.specialization, doctor.qualification),
            joined(
              doctor.experience_years != null && `${doctor.experience_years} years`,
              doctor.consultation_fee != null && `₹${doctor.consultation_fee}`,
            ),
            doctor.next_date && `Next free: ${formatDate(doctor.next_date)}`,
          ]
            .filter(Boolean)
            .join('\n')}
          disabled={disabled}
          onPress={() => choose('select_doctor', doctor.name, { doctor_id: doctor.id })}
        />
      ))}
    </View>
  );
}

function Slots({ card, disabled, choose }: CardProps<SlotPickerCard>) {
  const date = card.selected_date;
  return (
    <View style={styles.card}>
      <Text style={styles.title}>{card.doctor_name}</Text>
      <Text style={styles.label}>Choose a date</Text>
      <View style={styles.chips}>
        {card.dates.map((day) => (
          <Chip
            key={day}
            label={formatDate(day)}
            chosen={day === date}
            disabled={disabled}
            onPress={() => choose('select_date', formatDate(day), { date: day })}
          />
        ))}
      </View>
      {date && (
        <>
          <Text style={styles.label}>Choose a time</Text>
          <View style={styles.chips}>
            {card.slots.map((time) => (
              <Chip
                key={time}
                label={time}
                chosen={false}
                disabled={disabled}
                onPress={() => choose('select_slot', joined(formatDate(date), time), { date, time })}
              />
            ))}
          </View>
        </>
      )}
    </View>
  );
}

function PatientDetail({ card }: { card: ConfirmBookingCard | BookingConfirmedCard }) {
  const { patient_name: name, patient_relationship: relationship } = card;
  return <Detail label="Patient" value={relationship ? `${name} (${relationship})` : name} />;
}

/** The details of a booking, the same before and after confirming. */
function BookingDetails({ card }: { card: ConfirmBookingCard | BookingConfirmedCard }) {
  return (
    <>
      <PatientDetail card={card} />
      <Detail label="Doctor" value={card.doctor_name} />
      {!!card.department && <Detail label="Department" value={card.department} />}
    </>
  );
}

function BookingNotes({ card }: { card: ConfirmBookingCard | BookingConfirmedCard }) {
  return (
    <>
      {!!card.reason && <Text style={styles.note}>Reason: {card.reason}</Text>}
      {!!card.insurance && <Text style={styles.note}>Insurance: {card.insurance}</Text>}
    </>
  );
}

function ConfirmBooking({ card, disabled, choose }: CardProps<ConfirmBookingCard>) {
  const [reason, setReason] = useState('');
  const rescheduling = card.mode === 'reschedule';
  return (
    <View style={styles.card}>
      {rescheduling ? (
        <>
          <PatientDetail card={card} />
          <View style={styles.sides}>
            <Side
              label={card.old_label ?? 'Old'}
              lines={[card.old_date && formatDate(card.old_date, true), card.old_time, card.old_doctor_name, card.old_department]}
            />
            <Side
              isNew
              label={card.new_label ?? 'New'}
              lines={[formatDate(card.date, true), card.time, card.doctor_name, card.department]}
            />
          </View>
        </>
      ) : (
        <>
          <BookingDetails card={card} />
          <Detail label="Date and time" value={when(card.date, card.time)} />
        </>
      )}
      {card.consultation_fee != null && <Detail label="Consultation fee" value={`₹${card.consultation_fee}`} />}
      <BookingNotes card={card} />
      {rescheduling && (
        <ReasonInput label="Reason for the change" value={reason} onChangeText={setReason} editable={!disabled} />
      )}
      <Buttons
        buttons={card.buttons}
        disabled={disabled}
        onPress={(type, title) => choose(type, title, rescheduling ? { reason: reason.trim() || undefined } : undefined)}
      />
    </View>
  );
}

interface SideProps {
  label: string;
  lines: (string | undefined)[];
  isNew?: boolean;
}

/** The old or the new details of a change, next to each other. */
function Side({ label, lines, isNew = false }: SideProps) {
  return (
    <View style={[styles.side, isNew && styles.newSide]}>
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
  return (
    <View style={styles.card}>
      {card.title ? <Text style={styles.title}>{card.title}</Text> : <StatusBadge status="CONFIRMED" />}
      <Detail label="Booking number" value={card.booking_id} />
      <BookingDetails card={card} />
      <Detail label="Date and time" value={when(card.date, card.time)} />
      <BookingNotes card={card} />
    </View>
  );
}

function AppointmentActions({ card, disabled, choose }: CardProps<AppointmentActionsCard>) {
  const item: CardAppointment = card.appointment;
  return (
    <View style={styles.card}>
      <StatusBadge status={item.status} label={item.status_label} />
      {!!item.patient_name && <Detail label="Patient" value={item.patient_name} />}
      <Detail label="Doctor" value={[item.doctor_name, item.department].filter(Boolean).join(', ')} />
      <Detail label="Date and time" value={when(item.date, item.time)} />
      <Detail label="Booking number" value={item.booking_id} />
      <Buttons
        buttons={card.buttons}
        disabled={disabled}
        onPress={(type, title) => choose(type, title, { booking_id: item.booking_id })}
      />
    </View>
  );
}

function FileDetails({ card }: { card: FileCard }) {
  return (
    <View style={styles.card}>
      {/* The button of a PDF has the date already. */}
      {!!card.date && card.media_type.startsWith('image/') && (
        <Text style={styles.label}>{formatDate(card.date, true)}</Text>
      )}
      {!!card.note && <Text style={styles.note}>{card.note}</Text>}
      <FileButton file={{ type: card.media_type, url: card.url, name: card.name }} date={card.date} />
    </View>
  );
}

function RecordSummary({ card }: { card: RecordSummaryCard }) {
  return (
    <View style={styles.card}>
      <Text style={styles.title}>{card.title}</Text>
      {card.items.map((item, index) => (
        <View key={index}>
          <Text selectable style={styles.item}>
            {item.label}
          </Text>
          {!!(item.value || item.date) && (
            <Text selectable style={styles.label}>
              {joined(item.value, item.date && formatDate(item.date, true))}
            </Text>
          )}
        </View>
      ))}
      {!!card.note && <Text style={styles.label}>{card.note}</Text>}
    </View>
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
    <ActionButton key={type} title={title} secondary={index > 0} disabled={disabled} onPress={() => onPress(type, title)} />
  ));
}

const styles = StyleSheet.create({
  list: { gap: 8 },
  card: {
    gap: 10,
    padding: 14,
    borderRadius: 12,
    borderWidth: 1,
    borderColor: colors.border,
    backgroundColor: colors.card,
  },
  title: { color: colors.text, fontSize: 16, fontWeight: '700' },
  label: { color: colors.muted },
  note: { color: colors.text, fontSize: 16 },
  item: { color: colors.text, fontSize: 15, fontWeight: '600' },
  sides: { flexDirection: 'row', gap: 8 },
  side: { flex: 1, gap: 4, padding: 10, borderRadius: 8, borderWidth: 1, borderColor: colors.border },
  newSide: { borderColor: colors.primary },
  chips: { flexDirection: 'row', flexWrap: 'wrap', gap: 8 },
});
