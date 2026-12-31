import { useTranslate } from '../i18n/LanguageContext';
import type { TextKey } from '../i18n/strings';
import { Badge, type Tone } from '../ui';

const STATUSES: Record<string, { label: TextKey; tone: Tone }> = {
  CONFIRMED: { label: 'statusConfirmed', tone: 'success' },
  BOOKED: { label: 'booked', tone: 'success' },
  COMPLETED: { label: 'statusCompleted', tone: 'info' },
  CANCELLED: { label: 'statusCancelled', tone: 'danger' },
  RESCHEDULED: { label: 'statusRescheduled', tone: 'accent' },
  NO_SHOW: { label: 'statusMissed', tone: 'warning' },
};

/** Of bills and insurance policies. The chat sends their names. */
const BILLING_TONES: Record<string, Tone> = {
  PAID: 'success',
  PARTLY_PAID: 'warning',
  UNPAID: 'danger',
  ACTIVE: 'success',
};

/** In the chat a booked appointment is shown as pending, and a cancelled one is not an alarm. */
const CHAT_TONES: Record<string, Tone> = {
  BOOKED: 'warning',
  CANCELLED: 'neutral',
  RESCHEDULED: 'neutral',
};

interface StatusBadgeProps {
  status?: string | null;
  /** The chat's own name for the status, in its language. */
  label?: string;
  /** For a column of a table. */
  small?: boolean;
}

export function StatusBadge({ status, label, small = false }: StatusBadgeProps) {
  const t = useTranslate();
  const known = STATUSES[status ?? ''] ?? { label: 'statusUnknown' as const, tone: 'neutral' as const };
  const tone = (label && (CHAT_TONES[status ?? ''] ?? BILLING_TONES[status ?? ''])) || known.tone;
  return <Badge label={label ?? t(known.label)} tone={tone} small={small} />;
}
