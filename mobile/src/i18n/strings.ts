import type { ChatLanguage } from '../api/types';

/**
 * The single place for the app's own translated texts. To translate a text, add its key to the language
 * below. Texts without a translation are shown in English. `{name}` marks a value that is filled in.
 * The chat is translated by the server.
 */
const en = {
  profile: 'Profile',
  openProfile: 'Open profile',
  backToHome: 'Back to Home',
  name: 'Name',
  age: 'Age',
  gender: 'Gender',
  patientId: 'Patient ID',
  mobileNumber: 'Mobile number',
  unknown: 'Not available',
  familyMembers: 'Family members',
  noFamilyMembers: 'No family members yet.',
  addFamilyMember: 'Add family member',
  edit: 'Edit',
  editDetails: 'Edit details',
  familyLimit: 'You can add up to {max} family members. To make a change, please ask the hospital.',
  memberAdded: 'Family member added.',
  memberSaved: 'Changes saved.',
  alreadyAdded: 'This person is already in your account.',
  onlyHospitalCanChange: 'Your details cannot be changed in the app. Please contact the hospital front desk.',
  mobileNumberFixed: 'To change your mobile number, contact the hospital front desk',
  deskSeesChanges: 'There is an appointment coming up. The hospital desk will see the updated details.',
  confirmChange: 'This updates your hospital record. Continue?',
  continue: 'Continue',
  cancel: 'Cancel',
  patientIdFixed: 'The patient ID cannot be changed.',
  firstName: 'First name',
  lastName: 'Last name',
  optional: '(optional)',
  dateOfBirth: 'Date of birth',
  chooseDate: 'Choose a date',
  relationship: 'Relationship',
  save: 'Save',
  done: 'Done',
  close: 'Close',
  language: 'Language',
  languageNotSaved: 'Saved on this phone only. It will be saved to your account when there is a connection.',
  signOut: 'Sign out',
  signOutQuestion: 'Sign out of the app?',
  signOutExplained: 'You will need a new WhatsApp code to sign in again.',
  signOutConfirm: 'Yes, sign out',
  staySignedIn: 'Stay signed in',
  version: 'Version {version} (build {build})',
  male: 'Male',
  female: 'Female',
  otherGender: 'Other',
  spouse: 'Spouse',
  child: 'Child',
  parent: 'Parent',
  otherRelationship: 'Other',
  familyMember: 'Family member',
  years: '{count} years',
  oneYear: '1 year',
  months: '{count} months',
  oneMonth: '1 month',
  underOneMonth: 'Under 1 month',
  enterFirstName: 'Enter the first name',
  nameNeedsLetters: 'The name must contain letters',
  enterDateOfBirth: 'Choose the date of birth',
  dateInFuture: 'The date of birth cannot be in the future',
  dateTooOld: 'The date of birth cannot be more than 120 years ago',
  chooseGender: 'Choose the gender',
  chooseRelationship: 'Choose the relationship',
};

export type TextKey = keyof typeof en;
export type Translate = (key: TextKey, values?: Record<string, string | number>) => string;

// The same words as in the chat (backend/mobile_api/services/chat_texts.py).
const translations: Record<Exclude<ChatLanguage, 'en'>, Partial<Record<TextKey, string>>> = {
  ta: { spouse: 'துணைவர்', familyMember: 'குடும்ப உறுப்பினர்' },
  hi: { spouse: 'पति/पत्नी', familyMember: 'परिवार का सदस्य' },
  te: { spouse: 'జీవిత భాగస్వామి', familyMember: 'కుటుంబ సభ్యుడు' },
  ml: { spouse: 'പങ്കാളി', familyMember: 'കുടുംബാംഗം' },
  kn: { spouse: 'ಸಂಗಾತಿ', familyMember: 'ಕುಟುಂಬದ ಸದಸ್ಯ' },
  ur: { spouse: 'شریک حیات', familyMember: 'خاندان کا فرد' },
};

export function translate(language: ChatLanguage, key: TextKey, values: Record<string, string | number> = {}): string {
  const text = (language === 'en' ? undefined : translations[language][key]) ?? en[key];
  return text.replace(/\{(\w+)\}/g, (mark, name: string) => String(values[name] ?? mark));
}

export function isRtl(language: ChatLanguage): boolean {
  return language === 'ur';
}
