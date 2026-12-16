const WEEKDAYS = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

/** "2026-12-18" -> "Fri 18 Dec", or "Fri 18 Dec 2026" with the year. The date is the hospital's and is never converted to the phone's timezone. */
export function formatDate(date: string, withYear = false): string {
  const [year, month, day] = date.split('-').map(Number);
  if (!year || !month || !day) return date;
  const weekday = new Date(Date.UTC(year, month - 1, day)).getUTCDay();
  return `${WEEKDAYS[weekday]} ${day} ${MONTHS[month - 1]}${withYear ? ` ${year}` : ''}`;
}

/** "2026-10-13" -> "13 Oct 2026", for use inside a sentence or a title. */
export function formatDay(date: string): string {
  return formatDate(date, true).replace(/^[A-Z][a-z]{2} /, '');
}

/** HH:MM on the phone's clock. */
export function formatTime(time: Date): string {
  return [time.getHours(), time.getMinutes()].map((part) => String(part).padStart(2, '0')).join(':');
}
