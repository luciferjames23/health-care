import type { DependentRelationship, Gender, Patient, PatientDetail, PatientUpdate } from '../api/types';
import type { TextKey, Translate } from '../i18n/strings';

/** Also the server's limit. */
export const MAX_AGE = 120;

export const GENDERS: { value: Gender; label: TextKey }[] = [
  { value: 'Male', label: 'male' },
  { value: 'Female', label: 'female' },
  { value: 'Other', label: 'otherGender' },
];

export const RELATIONSHIPS: { value: DependentRelationship; label: TextKey }[] = [
  { value: 'SPOUSE', label: 'spouse' },
  { value: 'CHILD', label: 'child' },
  { value: 'PARENT', label: 'parent' },
  { value: 'OTHER', label: 'otherRelationship' },
];

const GENERAL: Record<string, DependentRelationship> = {
  SPOUSE: 'SPOUSE',
  CHILD: 'CHILD',
  SON: 'CHILD',
  DAUGHTER: 'CHILD',
  PARENT: 'PARENT',
  FATHER: 'PARENT',
  MOTHER: 'PARENT',
  OTHER: 'OTHER',
};

/** One of the choices above. Null when the hospital has no relationship for this patient. */
export function toRelationship(relationship: string): DependentRelationship | null {
  return GENERAL[relationship] ?? null;
}

export function relationshipLabel(relationship: string): TextKey {
  const general = toRelationship(relationship);
  return RELATIONSHIPS.find(({ value }) => value === general)?.label ?? 'familyMember';
}

const OWN_NAMES: Record<string, TextKey> = {
  SELF: 'self',
  SON: 'son',
  DAUGHTER: 'daughter',
  FATHER: 'father',
  MOTHER: 'mother',
};

/** More exact than relationshipLabel, which only has the choices of the form. */
export function relationshipName(relationship: string): TextKey {
  return OWN_NAMES[relationship] ?? relationshipLabel(relationship);
}

const TITLES = /^(dr|mr|mrs|ms|miss|prof)\.?$/i;

/** The words of a name without "Dr." and the like. */
export function nameWords(name: string): string[] {
  return name.split(/[\s.]+/).filter((word) => word && !TITLES.test(word));
}

/** "Mrs. Asha Rao" -> "Asha". An initial alone is no name to call somebody by: "S. Kumar" stays "S Kumar". */
export function firstName(name: string): string {
  const words = nameWords(name);
  return (words[0]?.length === 1 ? words.join(' ') : words[0]) ?? name;
}

/** Older records also have "M", "F" or "female". */
export function toGender(value: string | null | undefined): Gender | null {
  const first = value?.trim().charAt(0).toUpperCase();
  return first === 'M' ? 'Male' : first === 'F' ? 'Female' : first === 'O' ? 'Other' : null;
}

/** YYYY-MM-DD of the phone's own date, never converted to another timezone. */
export function toIsoDate(date: Date): string {
  const part = (value: number, length: number) => String(value).padStart(length, '0');
  return `${part(date.getFullYear(), 4)}-${part(date.getMonth() + 1, 2)}-${part(date.getDate(), 2)}`;
}

/** The earliest date of birth that is accepted. */
export function oldestDate(today = new Date()): Date {
  return new Date(today.getFullYear() - MAX_AGE, today.getMonth(), today.getDate());
}

export function ageText(dateOfBirth: string | null | undefined, t: Translate, today = new Date()): string {
  const [year, month, day] = (dateOfBirth ?? '').split('-').map(Number);
  if (!year || !month || !day) return t('unknown');
  let months = (today.getFullYear() - year) * 12 + (today.getMonth() + 1 - month);
  if (today.getDate() < day) months -= 1;
  if (months < 1) return t('underOneMonth');
  if (months < 12) return months === 1 ? t('oneMonth') : t('months', { count: months });
  return yearsText(Math.floor(months / 12), t);
}

export function yearsText(count: number, t: Translate): string {
  return count === 1 ? t('oneYear') : t('years', { count });
}

export interface MemberValues {
  firstName: string;
  lastName: string;
  /** YYYY-MM-DD, or empty. */
  dateOfBirth: string;
  gender: Gender | null;
  relationship: DependentRelationship | null;
}

export type MemberErrors = Partial<Record<keyof MemberValues, TextKey>>;

export const tidy = (name: string) => name.trim().replace(/\s+/g, ' ');
// Letters of every script count, so this only refuses names of digits and punctuation.
const hasLetters = (name: string) => /[^\d\s!-/:-@[-`{-~]/.test(name);

/** What has to be corrected, by field. The server checks everything again. */
export function checkMember(values: MemberValues, needsRelationship: boolean, today = new Date()): MemberErrors {
  const errors: MemberErrors = {};
  const first = tidy(values.firstName);
  const last = tidy(values.lastName);
  if (!first) errors.firstName = 'enterFirstName';
  else if (!hasLetters(first)) errors.firstName = 'nameNeedsLetters';
  if (last && !hasLetters(last)) errors.lastName = 'nameNeedsLetters';
  if (!values.dateOfBirth) errors.dateOfBirth = 'enterDateOfBirth';
  else if (values.dateOfBirth > toIsoDate(today)) errors.dateOfBirth = 'dateInFuture';
  else if (values.dateOfBirth < toIsoDate(oldestDate(today))) errors.dateOfBirth = 'dateTooOld';
  if (!values.gender) errors.gender = 'chooseGender';
  if (needsRelationship && !values.relationship) errors.relationship = 'chooseRelationship';
  return errors;
}

// ASCII digits and punctuation, except what is written inside names: . ' -
const NOT_IN_NAMES = /[!-&(-,/-@[-`{-~]/;

/** For a new patient who registers in the app. */
export function checkRegistration(values: MemberValues, today = new Date()): MemberErrors {
  const errors = checkMember(values, false, today);
  if (!errors.firstName && NOT_IN_NAMES.test(values.firstName)) errors.firstName = 'nameOnlyLetters';
  if (!errors.lastName && NOT_IN_NAMES.test(values.lastName)) errors.lastName = 'nameOnlyLetters';
  return errors;
}

/** Only what is different from the saved details, so that nothing else is touched. */
export function changedDetails(values: MemberValues, saved: PatientDetail): PatientUpdate {
  const changes: PatientUpdate = {};
  const first = tidy(values.firstName);
  const last = tidy(values.lastName);
  if (first !== saved.first_name) changes.first_name = first;
  if (last !== saved.last_name) changes.last_name = last;
  if (values.dateOfBirth !== saved.date_of_birth) changes.date_of_birth = values.dateOfBirth;
  if (values.gender && values.gender !== toGender(saved.gender)) changes.gender = values.gender;
  if (!saved.is_self && values.relationship && values.relationship !== toRelationship(saved.relationship)) {
    changes.relationship = values.relationship;
  }
  return changes;
}

/** Someone in the account with the same name and date of birth, other than the patient that is edited. */
export function findDuplicate(values: MemberValues, patients: Patient[], editedId?: number): Patient | undefined {
  const name = tidy(`${values.firstName} ${values.lastName}`).toLowerCase();
  return patients.find(
    (patient) =>
      patient.id !== editedId &&
      patient.date_of_birth === values.dateOfBirth &&
      tidy(patient.name).toLowerCase() === name,
  );
}
