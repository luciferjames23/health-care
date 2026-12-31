import { StyleSheet, Text } from 'react-native';

import type { BillingCard } from '../../api/types';
import { CardHeader } from '../../components/CardParts';
import { formatDate } from '../../formatDate';
import { useTranslate } from '../../i18n/LanguageContext';
import type { Translate } from '../../i18n/strings';
import { Card, Divider, palette, type, type IconName } from '../../ui';
import type { TableRow } from './columnWidths';
import { DataTable } from './DataTable';

const ICONS: Record<BillingCard['type'], IconName> = {
  bill_table: 'receipt-outline',
  balance_summary: 'wallet-outline',
  payment_table: 'card-outline',
  insurance_status: 'shield-checkmark-outline',
};

const day = (t: Translate, date?: string) => (date ? formatDate(t, date, true) : '-');

/** Bills, the balance, payments or insurance, as a table like the appointments. Nothing can be tapped. */
export function BillingDetails({ card }: { card: BillingCard }) {
  const t = useTranslate();
  const table = toTable(t, card);
  if (!table) {
    // From the history, where amounts are not kept.
    return (
      <Card>
        <CardHeader icon={ICONS[card.type]} title={t('billingNotKept', { count: card.row_count })} />
      </Card>
    );
  }
  return (
    <Card>
      <CardHeader icon={ICONS[card.type]} title={card.title ?? t('bills')} subtitle={card.patient_name} />
      <DataTable {...table} />
      {card.type === 'insurance_status' && !!card.visits?.length && (
        <>
          <Divider />
          <Text style={styles.label}>{card.visits_title}</Text>
          {card.visits.map((visit, index) => (
            <Text key={index} style={styles.text}>{`${day(t, visit.date)}: ${visit.status_label}`}</Text>
          ))}
        </>
      )}
    </Card>
  );
}

function toTable(t: Translate, card: BillingCard): { header: string[]; rows: TableRow[] } | null {
  if (!card.columns) return null;
  switch (card.type) {
    case 'bill_table': {
      const { date, bill_no, description, amount, status } = card.columns;
      return {
        header: [date, description, amount, status],
        rows: (card.bills ?? []).map((bill, index) => ({
          key: String(index),
          cells: [day(t, bill.date), bill.description, bill.amount, { status: bill.status, label: bill.status_label }],
          footer: `${bill_no}: ${bill.bill_no}`,
        })),
      };
    }
    case 'balance_summary': {
      const { total_due, unpaid_bills, oldest_unpaid } = card.columns;
      return {
        header: [total_due, unpaid_bills, oldest_unpaid],
        rows: [{ key: 'balance', cells: [card.total_due ?? '-', String(card.unpaid_bills ?? '-'), day(t, card.oldest_unpaid)] }],
      };
    }
    case 'payment_table': {
      const { date, method, amount, reference } = card.columns;
      return {
        header: [date, method, amount, reference],
        rows: (card.payments ?? []).map((payment, index) => ({
          key: String(index),
          cells: [day(t, payment.date), payment.method, payment.amount, payment.reference ?? '-'],
          footer: payment.note,
        })),
      };
    }
    case 'insurance_status': {
      const { provider, policy_no, status } = card.columns;
      return {
        header: [provider, policy_no, status],
        rows: (card.policies ?? []).map((policy, index) => ({
          key: String(index),
          cells: [policy.provider, policy.policy_no ?? '-', { status: policy.status, label: policy.status_label }],
        })),
      };
    }
  }
}

const styles = StyleSheet.create({
  label: { ...type.small, color: palette.muted, fontWeight: '600' },
  text: { ...type.body, color: palette.text },
});
