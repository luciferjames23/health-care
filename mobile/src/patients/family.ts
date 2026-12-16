import type { DependentRelationship, Gender, Patient } from '../api/types';
import type { TextKey, Translate } from '../i18n/strings';

/** The server's limit: MAX_DEPENDENTS in backend/mobile_api/services/dependent_service.py. */
export const MAX_DEPENDENTS = 6;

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

const RELATIONSHIP_LABELS: Record<string, TextKey> = {
  SPOUSE: 'spouse',
  CHILD: 'child',
  SON: 'son',
  DAUGHTER: 'daughter',
  PARENT: 'parent',
  FATHER: 'father',
  MOTHER: 'mother',
};

export function relationshipLabel(relationship: string): TextKey {
  return RELATIONSHIP_LABELS[relationship] ?? 'otherRelationship';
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

export function ageText(dateOfBirth: string | null | undefined, t: Translate, today = new Date()): string {
  const [year, month, day] = (dateOfBirth ?? '').split('-').map(Number);
  if (!year || !month || !day) return t('unknown');
  let months = (today.getFullYear() - year) * 12 + (today.getMonth() + 1 - month);
  if (today.getDate() < day) months -= 1;
  if (months < 1) return t('underOneMonth');
  if (months < 12) return months === 1 ? t('oneMonth') : t('months', { count: months });
  const years = Math.floor(months / 12);
  return years === 1 ? t('oneYear') : t('years', { count: years });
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

const tidy = (name: string) => name.trim().replace(/\s+/g, ' ');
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
  if (!values.gender) errors.gender = 'chooseGender';
  if (needsRelationship && !values.relationship) errors.relationship = 'chooseRelationship';
  return errors;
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
