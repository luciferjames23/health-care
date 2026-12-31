import { StyleSheet, Text } from 'react-native';

import { useTranslate } from '../i18n/LanguageContext';
import type { TextKey } from '../i18n/strings';

const STATUSES: Record<string, { label: TextKey; color: string; background: string }> = {
  CONFIRMED: { label: 'statusConfirmed', color: '#166534', background: '#DCFCE7' },
  BOOKED: { label: 'booked', color: '#166534', background: '#DCFCE7' },
  COMPLETED: { label: 'statusCompleted', color: '#1E40AF', background: '#DBEAFE' },
  CANCELLED: { label: 'statusCancelled', color: '#991B1B', background: '#FEE2E2' },
  RESCHEDULED: { label: 'statusRescheduled', color: '#6B21A8', background: '#F3E8FF' },
  NO_SHOW: { label: 'statusMissed', color: '#92400E', background: '#FEF3C7' },
};

/** Of bills and insurance policies. The chat sends their names. */
const BILLING_COLORS: Record<string, typeof GREY> = {
  PAID: { color: '#166534', background: '#DCFCE7' },
  PARTLY_PAID: { color: '#92400E', background: '#FEF3C7' },
  UNPAID: { color: '#991B1B', background: '#FEE2E2' },
  ACTIVE: { color: '#166534', background: '#DCFCE7' },
};

const GREY = { color: '#374151', background: '#E5E7EB' };

/** In the chat a booked appointment is shown as pending, and a cancelled one is not an alarm. */
const CHAT_COLORS: Record<string, typeof GREY> = {
  BOOKED: { color: '#92400E', background: '#FEF3C7' },
  CANCELLED: GREY,
  RESCHEDULED: GREY,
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
  const known = STATUSES[status ?? ''] ?? { label: 'statusUnknown' as const, ...GREY };
  const { color, background } = (label && (CHAT_COLORS[status ?? ''] ?? BILLING_COLORS[status ?? ''])) || known;
  return <Text style={[styles.badge, small && styles.small, { color, backgroundColor: background }]}>{label ?? t(known.label)}</Text>;
}

const styles = StyleSheet.create({
  badge: {
    alignSelf: 'flex-start',
    overflow: 'hidden', // rounds the background on iOS
    paddingVertical: 4,
    paddingHorizontal: 10,
    borderRadius: 12,
    fontSize: 13,
    fontWeight: '600',
  },
  small: { paddingVertical: 2, paddingHorizontal: 6, borderRadius: 8, fontSize: 11 },
});
