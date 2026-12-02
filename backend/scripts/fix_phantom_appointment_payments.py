"""
One-time cleanup: void phantom "PAY-OPD-<booking>" payment rows.

Before the fix, booking an appointment through WhatsApp created a SUCCESS payment row
"PAY-OPD-<booking_id>" (always Rs. 500) before the patient's real payment was linked to
the appointment, so every such appointment showed two payments (e.g. 499 + 500 = 999).

A PAY-OPD row is voided only when the same appointment ALSO has a real received payment
(any other non-refund payment row in a received status). Standalone PAY-OPD rows are not
touched. Voided rows are kept (payment_status -> 'CANCELLED'), each change is written to
audit_logs with the original values, and the affected bills' status is recomputed from the
single source of truth (services.appointment_payments).

Usage (from backend/):
    python scripts/fix_phantom_appointment_payments.py            # dry run (no changes)
    python scripts/fix_phantom_appointment_payments.py --apply    # apply the correction
Safe to re-run: already-voided rows are no longer matched.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import db_config  # noqa: E402
from services.appointment_payments import RECEIVED_PAYMENT_STATUSES, get_bill_amount_paid, get_appointment_amount_paid  # noqa: E402

_STATUS_PLACEHOLDERS = ", ".join(["%s"] * len(RECEIVED_PAYMENT_STATUSES))

FIND_PHANTOMS_SQL = f"""
    SELECT p.id, p.payment_reference, p.appointment_id, a.booking_id, p.bill_id, p.amount,
           p.payment_method, p.payment_status, p.transaction_reference
    FROM payments p
    JOIN appointments a ON a.id = p.appointment_id
    WHERE p.payment_reference LIKE 'PAY-OPD-%%'
      AND UPPER(p.payment_status) = 'SUCCESS'
      AND EXISTS (
          SELECT 1 FROM payments q
          WHERE q.appointment_id = p.appointment_id
            AND q.id <> p.id
            AND q.payment_reference NOT LIKE 'PAY-OPD-%%'
            AND UPPER(COALESCE(q.payment_status, '')) IN ({_STATUS_PLACEHOLDERS})
            AND NOT EXISTS (SELECT 1 FROM refunds r WHERE r.refund_reference = q.payment_reference)
      )
    ORDER BY p.id
"""


def main(apply: bool) -> int:
    conn = db_config.get_db_connection()
    cur = conn.cursor()
    try:
        cur.execute(FIND_PHANTOMS_SQL, RECEIVED_PAYMENT_STATUSES)
        rows = cur.fetchall()
        print(f"{'APPLY' if apply else 'DRY RUN'}: {len(rows)} phantom payment row(s) found")
        affected_bills = set()
        for pid, ref, appt_id, booking, bill_id, amount, method, status, txn in rows:
            before = get_appointment_amount_paid(appt_id, cur=cur)
            print(f"  payment {pid} {ref} Rs.{amount} on {booking} (bill {bill_id}) | amount paid now Rs.{before}")
            if not apply:
                continue
            cur.execute("UPDATE payments SET payment_status = 'CANCELLED', updated_at = CURRENT_TIMESTAMP WHERE id = %s;", (pid,))
            old_values = {"payment_reference": ref, "appointment_id": appt_id, "bill_id": bill_id, "amount": str(amount),
                          "payment_method": method, "payment_status": status, "transaction_reference": txn}
            cur.execute("""
                INSERT INTO audit_logs (action, entity_type, entity_id, old_values, new_values, reason)
                VALUES ('RECONCILE_PAYMENT', 'payments', %s, %s, %s, %s);
            """, (pid, json.dumps(old_values), json.dumps({"payment_status": "CANCELLED"}),
                  "Voided duplicate auto-generated PAY-OPD payment; the appointment's real payment is retained"))
            after = get_appointment_amount_paid(appt_id, cur=cur)
            print(f"      -> voided; amount paid now Rs.{after}")
            if bill_id:
                affected_bills.add(bill_id)

        for bill_id in sorted(affected_bills):
            cur.execute("SELECT net_amount, bill_status FROM bills WHERE bill_id = %s;", (bill_id,))
            row = cur.fetchone()
            if not row:
                continue
            net_amount, old_status = float(row[0] or 0), row[1]
            paid = float(get_bill_amount_paid(bill_id, cur=cur))
            new_status = "Settled" if paid >= net_amount else ("Partially Paid" if paid > 0 else "Pending")
            if new_status != old_status:
                cur.execute("UPDATE bills SET bill_status = %s WHERE bill_id = %s;", (new_status, bill_id))
            print(f"  bill {bill_id}: net Rs.{net_amount}, paid Rs.{paid}, status {old_status} -> {new_status}")

        if apply:
            conn.commit()
            print("Committed.")
        else:
            conn.rollback()
        return 0
    except Exception:
        conn.rollback()
        raise
    finally:
        cur.close()
        conn.close()


if __name__ == "__main__":
    sys.exit(main(apply="--apply" in sys.argv[1:]))
