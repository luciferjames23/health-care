// Mirrors docs/openapi_mobile.json. Dates are YYYY-MM-DD, times are HH:MM (hospital timezone).

export interface ApiErrorBody {
  error_code: string;
  message: string;
}

// Hospital
export interface Language {
  code: string;
  name: string;
}

export interface HospitalConfig {
  name: string;
  logo_url?: string | null;
  primary_color: string;
  /** The front desk. Like all below, hidden when missing. */
  support_phone?: string | null;
  emergency_phone?: string | null;
  address?: string | null;
  map_url?: string | null;
  visiting_hours?: string | null;
  opd_hours?: string | null;
  facilities?: string[];
  languages: Language[];
}

// Auth
export interface OtpRequestResult {
  expires_in: number;
  resend_after: number;
}

export interface TokenPair {
  access_token: string;
  refresh_token: string;
  expires_in: number;
}

export interface OtpVerifyResult extends TokenPair {
  patients: Patient[];
}

/** The code was right, but the number has no patient yet: the person can register. */
export interface OtpVerifyNewUser {
  is_new_user: true;
  registration_token: string;
  expires_in: number;
}

export interface RegisterBody {
  first_name: string;
  last_name: string;
  date_of_birth: string;
  gender: Gender;
}

export interface RegisterResult extends OtpVerifyResult {
  patient: Patient;
}

// Account
export interface Account {
  phone_last4: string;
  language: ChatLanguage;
  /** The hospital can switch off changing your own name, date of birth and gender. */
  can_edit_self: boolean;
  /** Appointment push notifications. Missing from older servers: then on. */
  notifications_enabled?: boolean;
}

// Patients
export type Gender = 'Male' | 'Female' | 'Other';
/** The server turns a child or parent into a son, daughter, father or mother when the gender says so. */
export type DependentRelationship =
  'SPOUSE' | 'CHILD' | 'SON' | 'DAUGHTER' | 'PARENT' | 'FATHER' | 'MOTHER' | 'OTHER';

export interface Patient {
  id: number;
  patient_code?: string | null;
  name: string;
  relationship: string;
  is_self: boolean;
  date_of_birth?: string | null;
  gender?: string | null;
}

export interface PatientDetail extends Patient {
  first_name: string;
  last_name: string;
  email?: string | null;
}

/** GET /patients/{id} */
export interface PatientOpen extends PatientDetail {
  /** Today or later. */
  has_coming_appointment: boolean;
}

export interface PatientList {
  primary_patient_id?: number | null;
  patients: Patient[];
}

/** Only the fields that are sent are changed. For the own patient with PATCH, without relationship and email. */
export interface PatientUpdate {
  first_name?: string;
  last_name?: string;
  date_of_birth?: string;
  gender?: Gender;
  relationship?: DependentRelationship;
  /** Can be cleared with null. */
  email?: string | null;
}

export interface DependentCreate {
  first_name: string;
  last_name?: string;
  date_of_birth: string;
  gender: Gender;
  relationship: DependentRelationship;
}

// Departments and doctors
export interface Department {
  id: number;
  name: string;
}

export interface Doctor {
  id: number;
  name: string;
  department: string;
  specialization?: string | null;
  experience_years?: number | null;
  consultation_fee?: number | null;
}

export interface DoctorDetail extends Doctor {
  department_id: number;
  qualification?: string | null;
}

// Appointments
export interface Appointment {
  booking_id: string;
  patient_id: number;
  patient_name: string;
  doctor_id?: number | null;
  doctor_name?: string | null;
  department?: string | null;
  date?: string | null;
  time?: string | null;
  status?: string | null;
  reason?: string | null;
  can_cancel: boolean;
  can_reschedule: boolean;
}

export interface AppointmentCreate {
  patient_id: number;
  doctor_id: number;
  date: string;
  time: string;
  reason?: string | null;
  idempotency_key: string;
}

export interface AppointmentCancel {
  reason: string;
}

export interface AppointmentReschedule {
  date: string;
  time: string;
  doctor_id?: number | null;
  reason: string;
}

// Help
export type CallbackTime = 'NOW' | 'MORNING' | 'AFTERNOON' | 'EVENING';

export interface CallbackRequest {
  patient_id: number;
  preferred_time: CallbackTime;
  /** Up to 200 characters. */
  note?: string;
}

// Chat
export type ChatLanguage = 'en' | 'ta' | 'hi' | 'te' | 'ml' | 'kn' | 'ur';

/** Needs text, quick_reply_id or action. An action is sent on its own. */
export interface ChatMessageRequest {
  patient_id: number;
  text?: string | null;
  quick_reply_id?: string | null;
  action?: CardTap;
  language?: ChatLanguage;
}

/** A tap on a card. flow_id and version are those of the card. */
export interface CardTap {
  type: string;
  flow_id?: number;
  version?: number;
  payload?: {
    department_id?: number;
    doctor_id?: number;
    date?: string;
    time?: string;
    booking_id?: string;
    reason?: string;
  };
}

interface CardBase {
  flow_id?: number;
  version?: number;
}

/** `type` is the action that a tap on the button sends. */
export interface CardButton {
  type: string;
  title: string;
}

export interface DoctorListCard extends CardBase {
  type: 'doctor_list';
  department_id?: number;
  department?: string;
  doctors: {
    id: number;
    name: string;
    specialization?: string;
    qualification?: string;
    experience_years?: number;
    consultation_fee?: number;
    next_date?: string;
  }[];
}

export interface SlotPickerCard extends CardBase {
  type: 'slot_picker';
  mode: 'book' | 'reschedule';
  doctor_id: number;
  doctor_name: string;
  booking_id?: string;
  dates: string[];
  selected_date?: string;
  slots: string[];
}

export interface ConfirmBookingCard extends CardBase {
  type: 'confirm_booking';
  mode: 'book' | 'reschedule';
  patient_name: string;
  /** "Self", "Son" and so on, in the chat's language. */
  patient_relationship?: string;
  doctor_name: string;
  department?: string;
  date: string;
  time: string;
  insurance?: string;
  /** Only for a change: what it is now, next to the new details. */
  old_date?: string;
  old_time?: string;
  old_doctor_name?: string;
  old_department?: string;
  old_label?: string;
  new_label?: string;
  reason?: string;
  consultation_fee?: number;
  buttons: CardButton[];
}

export interface BookingConfirmedCard extends CardBase {
  type: 'booking_confirmed';
  /** When an appointment was changed, not booked. */
  title?: string;
  booking_id: string;
  patient_name: string;
  patient_relationship?: string;
  doctor_name: string;
  department?: string;
  date: string;
  time: string;
  reason?: string;
  insurance?: string;
}

export interface CardAppointment {
  booking_id: string;
  /** Only when the account has more than one patient. */
  patient_name?: string;
  doctor_name?: string;
  department?: string;
  date?: string;
  time?: string;
  status?: string;
  /** In the chat's language. */
  status_label?: string;
}

/** The appointments of one patient. A tap on a button of a row sends its booking_id. */
export interface AppointmentTableCard extends CardBase {
  type: 'appointment_table';
  title: string;
  patient_name?: string;
  /** The names of the columns, in the chat's language. */
  columns: { when: string; doctor: string; department: string; status: string; booking_id: string };
  appointments: (CardAppointment & { buttons: CardButton[] })[];
}

export interface AppointmentActionsCard extends CardBase {
  type: 'appointment_actions';
  appointment: CardAppointment;
  buttons: CardButton[];
}

export interface FileCard extends CardBase {
  type: 'file';
  kind: string;
  name: string;
  media_type: string;
  /** Like ChatAttachment.url. */
  url: string;
  expires_at?: string;
  date?: string;
  /** What a radiologist found, or that it is not confirmed yet. */
  note?: string;
}

export interface RecordSummaryCard extends CardBase {
  type: 'record_summary';
  section: string;
  title: string;
  items: { label: string; value?: string; date?: string }[];
  note?: string;
}

/** Hospital information, the front desk or the emergency number. The app does the links itself. */
export interface ContactCard extends CardBase {
  type: 'contact';
  title: string;
  emergency?: boolean;
  rows: { label: string; value: string }[];
  /** `target` is the number or the URL. */
  links: { kind: 'call' | 'map' | 'help'; title: string; target?: string }[];
}

/** Read-only. Amounts are ready to show. Cards from the history only have `type` and `row_count`. */
interface BillingCardBase extends CardBase {
  row_count: number;
  title?: string;
  patient_name?: string;
}

export interface BillTableCard extends BillingCardBase {
  type: 'bill_table';
  /** The names of the columns, in the chat's language. */
  columns?: { date: string; bill_no: string; description: string; amount: string; status: string };
  bills?: {
    date?: string;
    bill_no: string;
    description: string;
    amount: string;
    status: string;
    status_label: string;
  }[];
}

export interface BalanceSummaryCard extends BillingCardBase {
  type: 'balance_summary';
  columns?: { total_due: string; unpaid_bills: string; oldest_unpaid: string };
  total_due?: string;
  unpaid_bills?: number;
  oldest_unpaid?: string;
}

export interface PaymentTableCard extends BillingCardBase {
  type: 'payment_table';
  columns?: { date: string; method: string; amount: string; reference: string };
  /** `reference` is the last 4 characters. `note` says that it was refunded. */
  payments?: { date?: string; method: string; amount: string; reference?: string; note?: string }[];
}

export interface InsuranceStatusCard extends BillingCardBase {
  type: 'insurance_status';
  columns?: { provider: string; policy_no: string; status: string };
  /** `policy_no` is the last 4 characters. */
  policies?: { provider: string; policy_no?: string; status: string; status_label: string }[];
  visits_title?: string;
  /** What was said about insurance when booking. */
  visits?: { date?: string; status_label: string }[];
}

export type BillingCard = BillTableCard | BalanceSummaryCard | PaymentTableCard | InsuranceStatusCard;

export type ChatCard =
  | DoctorListCard
  | SlotPickerCard
  | ConfirmBookingCard
  | BookingConfirmedCard
  | AppointmentTableCard
  | AppointmentActionsCard
  | FileCard
  | RecordSummaryCard
  | ContactCard
  | BillingCard;

export interface QuickReply {
  id: string;
  title: string;
}

export interface ChatAttachment {
  /** Media type, e.g. application/pdf. */
  type: string;
  /** Relative to the API base URL. Valid for 15 minutes. */
  url: string;
  name: string;
}

export interface ChatReply {
  reply: {
    text: string;
    quick_replies: QuickReply[];
    cards?: ChatCard[];
    attachments: ChatAttachment[];
  };
  intent: string;
}

export interface ChatHistoryItem {
  id: number;
  role: string;
  text: string;
  created_at?: string | null;
  /** Without files and medical results, which are not kept. Of billing cards only the type and number of rows. */
  cards?: ChatCard[];
}
