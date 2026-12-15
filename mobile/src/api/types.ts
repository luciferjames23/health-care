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
  support_phone?: string | null;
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

// Patients
export type Gender = 'Male' | 'Female' | 'Other';
export type DependentRelationship = 'SPOUSE' | 'SON' | 'DAUGHTER' | 'FATHER' | 'MOTHER' | 'OTHER';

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

export interface PatientList {
  primary_patient_id?: number | null;
  patients: Patient[];
}

/** Only the fields that are sent are changed. Only email can be cleared with null. */
export interface PatientUpdate {
  first_name?: string;
  last_name?: string;
  date_of_birth?: string;
  gender?: Gender;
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

// Chat
export type ChatLanguage = 'en' | 'ta' | 'hi' | 'te' | 'ml' | 'kn' | 'ur';

/** Needs text or quick_reply_id. */
export interface ChatMessageRequest {
  patient_id: number;
  text?: string | null;
  quick_reply_id?: string | null;
  language?: ChatLanguage;
}

export interface QuickReply {
  id: string;
  title: string;
}

export interface ChatAttachment {
  type: string;
  url: string;
  name: string;
}

export interface ChatReply {
  reply: {
    text: string;
    quick_replies: QuickReply[];
    attachments: ChatAttachment[];
  };
  intent: string;
}

export interface ChatHistoryItem {
  id: number;
  role: string;
  text: string;
  created_at?: string | null;
}
