import { StyleSheet, Text } from 'react-native';

const STATUSES: Record<string, { label: string; color: string; background: string }> = {
  CONFIRMED: { label: 'Confirmed', color: '#166534', background: '#DCFCE7' },
  BOOKED: { label: 'Booked', color: '#166534', background: '#DCFCE7' },
  COMPLETED: { label: 'Completed', color: '#1E40AF', background: '#DBEAFE' },
  CANCELLED: { label: 'Cancelled', color: '#991B1B', background: '#FEE2E2' },
  RESCHEDULED: { label: 'Rescheduled', color: '#6B21A8', background: '#F3E8FF' },
  NO_SHOW: { label: 'Missed', color: '#92400E', background: '#FEF3C7' },
};

/** The name of a status that a list should point out: not the normal one of an upcoming appointment. */
export function notableStatus(status?: string | null) {
  return status === 'CONFIRMED' || status === 'BOOKED' ? undefined : (STATUSES[status ?? '']?.label ?? status);
}

export function StatusBadge({ status }: { status?: string | null }) {
  const { label, color, background } = STATUSES[status ?? ''] ?? {
    label: status || 'Unknown',
    color: '#374151',
    background: '#E5E7EB',
  };
  return <Text style={[styles.badge, { color, backgroundColor: background }]}>{label}</Text>;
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
});
