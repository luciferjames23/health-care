import type { TextKey, Translate } from './i18n/strings';

// Own names of days and months, and not Intl: on Android its texts and digits depend on the version of the phone.
// The digits are always 0-9, like on the hospital's papers.
const DAYS: TextKey[] = ['daySun', 'dayMon', 'dayTue', 'dayWed', 'dayThu', 'dayFri', 'daySat'];
const MONTHS: TextKey[] = [
  'monthJan', 'monthFeb', 'monthMar', 'monthApr', 'monthMay', 'monthJun',
  'monthJul', 'monthAug', 'monthSep', 'monthOct', 'monthNov', 'monthDec',
];

function parts(date: string): [number, number, number] | null {
  const [year, month, day] = date.split('-').map(Number);
  return year && MONTHS[month - 1] && day ? [year, month, day] : null;
}

/** "2026-12-18" -> "Fri 18 Dec", or "Fri 18 Dec 2026" with the year. The date is the hospital's and is never converted to the phone's timezone. */
export function formatDate(t: Translate, date: string, withYear = false): string {
  const found = dateParts(t, date);
  return found ? t(withYear ? 'dateLong' : 'dateShort', { ...found, year: Number(date.slice(0, 4)) }) : date;
}

/** The parts of a date for a calendar tile, or null when it is not a date. */
export function dateParts(t: Translate, date: string): { weekday: string; day: number; month: string } | null {
  const found = parts(date);
  if (!found) return null;
  const [year, month, day] = found;
  return { weekday: t(DAYS[new Date(Date.UTC(year, month - 1, day)).getUTCDay()]), day, month: t(MONTHS[month - 1]) };
}

/** "2026-10-13" -> "13 Oct 2026", for use inside a sentence or a title. */
export function formatDay(t: Translate, date: string): string {
  const found = parts(date);
  return found ? `${found[2]} ${t(MONTHS[found[1] - 1])} ${found[0]}` : date;
}

/** "17:30" of the hospital -> "5:30 pm". Anything else stays as it is. */
export function formatClock(t: Translate, time: string): string {
  const match = /^(\d{1,2}):(\d{2})(:\d{2})?$/.exec(time);
  const hour = Number(match?.[1]);
  if (!match || hour > 23) return time;
  return t(hour < 12 ? 'timeAm' : 'timePm', { time: `${hour % 12 || 12}:${match[2]}` });
}

// The server has the dates and times of the hospital, in India unless HOSPITAL_TIMEZONE says otherwise, and does not
// tell the app its timezone. The phone's own may be another one, when the patient or the family is abroad.
const HOSPITAL_OFFSET = 330 * 60_000;
const DAY = 24 * 60 * 60_000;
const NEAR_MINUTES = 180;

/** "Today", "Tomorrow", or null for any other day. */
export function nearDay(t: Translate, date: string, now: Date): string | null {
  const found = parts(date);
  if (!found) return null;
  const today = Math.floor((now.getTime() + HOSPITAL_OFFSET) / DAY);
  const days = Date.UTC(found[0], found[1] - 1, found[2]) / DAY - today;
  return days === 0 ? t('today') : days === 1 ? t('tomorrow') : null;
}

/** "in 40 min" or "in 2 hours" up to 3 hours before, else null. Hours are rounded down: nobody should come late. */
export function timeUntil(t: Translate, date: string, time: string, now: Date): string | null {
  const found = parts(date);
  const clock = /^(\d{1,2}):(\d{2})/.exec(time);
  if (!found || !clock) return null;
  const at = Date.UTC(found[0], found[1] - 1, found[2], Number(clock[1]), Number(clock[2])) - HOSPITAL_OFFSET;
  const minutes = Math.ceil((at - now.getTime()) / 60_000);
  if (minutes <= 0 || minutes > NEAR_MINUTES) return null;
  if (minutes < 60) return t('inMinutes', { count: minutes });
  const hours = Math.floor(minutes / 60);
  return hours === 1 ? t('inOneHour') : t('inHours', { count: hours });
}

/** The day of a message on the phone's clock: "Today", "Yesterday", or the date. */
export function formatMessageDay(t: Translate, time: Date, now: Date): string {
  const days = (Date.UTC(now.getFullYear(), now.getMonth(), now.getDate()) - Date.UTC(time.getFullYear(), time.getMonth(), time.getDate())) / DAY;
  if (days === 0) return t('today');
  if (days === 1) return t('yesterday');
  const date = [time.getFullYear(), time.getMonth() + 1, time.getDate()].join('-');
  return formatDate(t, date, time.getFullYear() !== now.getFullYear());
}

/** The time on the phone's clock. */
export function formatTime(t: Translate, time: Date): string {
  return formatClock(t, `${time.getHours()}:${String(time.getMinutes()).padStart(2, '0')}`);
}

/** Keeps a short text on one line, such as "9:30 am". */
export const unbroken = (text: string) => text.replace(/ /g, '\u00A0');

/** Date and time of an appointment, as far as they are known. */
export function formatWhen(t: Translate, date?: string | null, time?: string | null, withYear = false): string {
  return [date && formatDate(t, date, withYear), time && unbroken(formatClock(t, time))].filter(Boolean).join(', ');
}

/** 1500 -> "₹1,500" and 150000.5 -> "₹1,50,000.50", in every language with the digits 0-9. */
export function formatAmount(amount: number): string {
  const [whole, decimals] = Math.abs(amount).toFixed(2).split('.');
  const grouped = whole.replace(/(\d)(?=(\d{2})*\d{3}$)/g, '$1,');
  return `${amount < 0 ? '-' : ''}₹${grouped}${decimals === '00' ? '' : `.${decimals}`}`;
}
