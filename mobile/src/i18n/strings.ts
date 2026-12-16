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
  editFamilyMember: 'Edit family member',
  familyLimit: 'You can add up to {max} family members. To make a change, please ask the hospital.',
  memberAdded: 'Family member added.',
  memberSaved: 'Changes saved.',
  alreadyAdded: 'This person is already in your account.',
  onlyHospitalCanChange: 'Only the hospital can change these details.',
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
  son: 'Son',
  daughter: 'Daughter',
  parent: 'Parent',
  father: 'Father',
  mother: 'Mother',
  otherRelationship: 'Other',
  years: '{count} years',
  oneYear: '1 year',
  months: '{count} months',
  oneMonth: '1 month',
  underOneMonth: 'Under 1 month',
  enterFirstName: 'Enter the first name',
  nameNeedsLetters: 'The name must contain letters',
  enterDateOfBirth: 'Choose the date of birth',
  dateInFuture: 'The date of birth cannot be in the future',
  chooseGender: 'Choose the gender',
  chooseRelationship: 'Choose the relationship',
};

export type TextKey = keyof typeof en;
export type Translate = (key: TextKey, values?: Record<string, string | number>) => string;

// The same words as in the chat (backend/mobile_api/services/chat_texts.py).
const translations: Record<Exclude<ChatLanguage, 'en'>, Partial<Record<TextKey, string>>> = {
  ta: { spouse: 'துணைவர்', son: 'மகன்', daughter: 'மகள்', father: 'அப்பா', mother: 'அம்மா' },
  hi: { spouse: 'पति/पत्नी', son: 'बेटा', daughter: 'बेटी', father: 'पिता', mother: 'माँ' },
  te: { spouse: 'జీవిత భాగస్వామి', son: 'కొడుకు', daughter: 'కూతురు', father: 'నాన్న', mother: 'అమ్మ' },
  ml: { spouse: 'പങ്കാളി', son: 'മകൻ', daughter: 'മകൾ', father: 'അച്ഛൻ', mother: 'അമ്മ' },
  kn: { spouse: 'ಸಂಗಾತಿ', son: 'ಮಗ', daughter: 'ಮಗಳು', father: 'ತಂದೆ', mother: 'ತಾಯಿ' },
  ur: { spouse: 'شریک حیات', son: 'بیٹا', daughter: 'بیٹی', father: 'والد', mother: 'والدہ' },
};

export function translate(language: ChatLanguage, key: TextKey, values: Record<string, string | number> = {}): string {
  const text = (language === 'en' ? undefined : translations[language][key]) ?? en[key];
  return text.replace(/\{(\w+)\}/g, (mark, name: string) => String(values[name] ?? mark));
}

export function isRtl(language: ChatLanguage): boolean {
  return language === 'ur';
}
