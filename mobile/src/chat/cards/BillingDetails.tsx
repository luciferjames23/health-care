import type { ReactNode } from 'react';
import { StyleSheet, Text, View } from 'react-native';

import { useAccount } from '../../account/AccountContext';
import type { BillingCard } from '../../api/types';
import { StatusBadge } from '../../appointments/StatusBadge';
import { colors } from '../../components/ui';
import { formatDate } from '../../formatDate';
import type { Translate } from '../../i18n/strings';

const day = (t: Translate, date?: string) => (date ? formatDate(t, date, true) : '-');

interface TableRow {
  cells: ReactNode[];
  /** Below the cells, over the whole width. */
  footer?: string;
}

/** Bills, the balance, payments or insurance, as a grid like the appointments. Nothing can be tapped. */
export function BillingDetails({ card }: { card: BillingCard }) {
  const { t } = useAccount();
  const table = toTable(t, card);
  if (!table) {
    // From the history, where amounts are not kept.
    return (
      <View style={[styles.table, styles.heading]}>
        <Text style={styles.muted}>{t('billingNotKept', { count: card.row_count })}</Text>
      </View>
    );
  }
  return (
    <View style={styles.table}>
      <View style={styles.heading}>
        {!!card.patient_name && <Text style={styles.patient}>{card.patient_name}</Text>}
        <Text style={styles.title}>{card.title}</Text>
      </View>
      {table.rows.length > 0 && (
        <View style={[styles.cells, styles.header]}>
          {table.header.map((title) => (
            <Text key={title} style={[styles.cell, styles.column]}>
              {title}
            </Text>
          ))}
        </View>
      )}
      {table.rows.map(({ cells, footer }, index) => (
        <View key={index} style={styles.row}>
          <View style={styles.cells}>
            {cells.map((cell, position) => (
              <View key={position} style={styles.cell}>
                {typeof cell === 'string' ? <Text style={styles.text}>{cell}</Text> : cell}
              </View>
            ))}
          </View>
          {!!footer && <Text style={styles.footer}>{footer}</Text>}
        </View>
      ))}
      {card.type === 'insurance_status' && !!card.visits?.length && (
        <View style={styles.row}>
          <Text style={styles.column}>{card.visits_title}</Text>
          {card.visits.map((visit, index) => (
            <Text key={index} style={styles.text}>{`${day(t, visit.date)}: ${visit.status_label}`}</Text>
          ))}
        </View>
      )}
    </View>
  );
}

function toTable(t: Translate, card: BillingCard): { header: string[]; rows: TableRow[] } | null {
  if (!card.columns) return null;
  switch (card.type) {
    case 'bill_table': {
      const { date, bill_no, description, amount, status } = card.columns;
      return {
        header: [date, description, amount, status],
        rows: (card.bills ?? []).map((bill) => ({
          cells: [
            day(t, bill.date),
            bill.description,
            bill.amount,
            <StatusBadge key="status" small status={bill.status} label={bill.status_label} />,
          ],
          footer: `${bill_no}: ${bill.bill_no}`,
        })),
      };
    }
    case 'balance_summary': {
      const { total_due, unpaid_bills, oldest_unpaid } = card.columns;
      return {
        header: [total_due, unpaid_bills, oldest_unpaid],
        rows: [{ cells: [card.total_due ?? '-', String(card.unpaid_bills ?? '-'), day(t, card.oldest_unpaid)] }],
      };
    }
    case 'payment_table': {
      const { date, method, amount, reference } = card.columns;
      return {
        header: [date, method, amount, reference],
        rows: (card.payments ?? []).map((payment) => ({
          cells: [day(t, payment.date), payment.method, payment.amount, payment.reference ?? '-'],
          footer: payment.note,
        })),
      };
    }
    case 'insurance_status': {
      const { provider, policy_no, status } = card.columns;
      return {
        header: [provider, policy_no, status],
        rows: (card.policies ?? []).map((policy) => ({
          cells: [
            policy.provider,
            policy.policy_no ?? '-',
            <StatusBadge key="status" small status={policy.status} label={policy.status_label} />,
          ],
        })),
      };
    }
  }
}

const styles = StyleSheet.create({
  table: {
    overflow: 'hidden',
    borderRadius: 12,
    borderWidth: 1,
    borderColor: colors.border,
    backgroundColor: colors.card,
  },
  heading: { padding: 10, gap: 2 },
  patient: { color: colors.text, fontSize: 17, fontWeight: '700' },
  title: { color: colors.muted, fontSize: 15, fontWeight: '600' },
  muted: { color: colors.muted },
  header: { padding: 8, borderTopWidth: 1, borderColor: colors.border, backgroundColor: colors.background },
  column: { color: colors.muted, fontSize: 12, fontWeight: '700' },
  row: { padding: 8, gap: 8, borderTopWidth: 1, borderColor: colors.border },
  cells: { flexDirection: 'row', alignItems: 'flex-start', gap: 6 },
  cell: { flex: 1 },
  text: { color: colors.text, fontSize: 13 },
  footer: { color: colors.muted, fontSize: 12 },
});
