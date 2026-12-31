# Payments (Razorpay)

Patients pay for a new WhatsApp appointment with a Razorpay payment link. The appointment is
booked when Razorpay's signed webhook confirms the payment. If it cannot be booked, the payment
is refunded automatically.

**Not paid online yet:** hospital bills and reschedule balances. The chat sends patients to the
hospital desk. The mobile app takes no payments.

**Test Mode only:** the code refuses keys that do not start with `rzp_test_`. See the
[go-live checklist](#go-live-checklist).

## Setup

1. Install the backend requirements (`razorpay` is in `backend/requirements.txt`).
2. Apply migrations 063 to 066 and 068 from `backend/migrations/`, in that order. Each is safe to
   run again. For example: `psql -d <database> -f backend/migrations/068_add_razorpay_refunds.sql`.
3. Set the variables below in `backend/.env`. Never commit that file. Its values win over
   variables set in the shell.
4. Create the webhook in the Razorpay dashboard and restart the backend.

### Environment variables

| Name | Purpose |
|---|---|
| `PAYMENT_MODE` | `razorpay`, or `mock` (default) for simulated payments with `MOCKTXN` references |
| `RAZORPAY_KEY_ID` | API key id |
| `RAZORPAY_KEY_SECRET` | API key secret |
| `RAZORPAY_WEBHOOK_SECRET` | Secret entered when the webhook was created. Not the API key secret |
| `ENVIRONMENT` | With `production`, the backend refuses to start unless `PAYMENT_MODE` is `razorpay` |
| `RAZORPAY_RECONCILE_ENABLED` | `false` stops the background job. Bookings and refunds are then **not retried** |
| `RAZORPAY_RECONCILE_INTERVAL_SECONDS` | How often the job runs (default 60) |
| `RAZORPAY_MAX_BOOKING_ATTEMPTS` | Booking attempts before the payment is refunded (default 5) |

### Webhook

- URL: `https://<public-host>/api/razorpay/webhook` (POST)
- Events: `payment_link.paid`, `payment_link.expired`, `payment_link.cancelled`,
  `payment.captured`, `payment.failed`, `order.paid`, `refund.processed`, `refund.failed`

Requests without a valid `X-Razorpay-Signature` get 400. If `RAZORPAY_WEBHOOK_SECRET` is empty,
every request gets 503.

Through an ngrok or Cloudflare tunnel, only a POST to exactly this path is let through. All
`/api/payments` paths stay blocked (`backend/mobile_api/tunnel_guard.py`).

## How a payment is handled

| Event | Result |
|---|---|
| Paid | Payment `SUCCESS`, then the appointment is booked and the patient gets the confirmation |
| Failed | Payment stays `PENDING`; the patient can try again on the same link |
| Same event again | Ignored: each event id is stored once in `razorpay_webhook_events` |
| Failed, expired or cancelled after paid or refunded | Ignored |
| Paid, but the slot is gone | Automatic refund |
| Paid on a closed link, paid twice, or wrong amount | Automatic refund, recorded as its own `payments` row (`PAYX-...`) |
| Paid in another currency, or the reference does not match | Not refunded: staff get an alert |

A temporary booking error is retried by the background job. After the last attempt the payment is
refunded.

## Refund flow

1. The refund is saved as a `PENDING` row in `refunds`, in the same transaction that marks the
   booking as failed. The payment becomes `REFUND_PENDING` and staff get an entry in the
   **escalations** list of the dashboard.
2. The patient is told in the channel they used: WhatsApp, or a chat message and a push
   notification for conversations of the mobile app.
3. The refund is sent to Razorpay, and the refund id (`rfnd_...`) is stored in
   `refunds.gateway_refund_id`.
4. When Razorpay reports it as processed, the refund becomes `SUCCESS`, the payment `REFUNDED`,
   and the patient is told again.

**One refund per payment.** A unique index allows one automatic refund per Razorpay payment. Every
request carries the same idempotency key, and existing refunds at Razorpay are checked first.

**Errors.** If Razorpay cannot be reached, the job tries again with growing pauses of up to one
hour. After three failed attempts staff get an alert.

**Refund failed at Razorpay.** It is not sent again. Staff get an alert and must refund it in the
Razorpay dashboard. The `refund.processed` webhook then closes the row.

**Cancellation and reschedule refunds** use the same API and can be partial. A payment that was not
made through Razorpay cannot be refunded this way: the patient is told that the billing desk will
complete it. In `mock` mode refunds are simulated.

### What staff should watch

- Dashboard escalations that mention a payment or a refund
- Rows in `razorpay_webhook_events` with result `needs_review`
- Log lines with `RAZORPAY_STAFF_ALERT` or `RAZORPAY_BOOKING_FAILED`

## Testing in Test Mode

You need Test Mode keys, a running backend, WhatsApp, and a tunnel to port 8000. In the Razorpay
dashboard, switch to **Test Mode** and create the webhook with the tunnel URL. Pay with
Razorpay's test cards or test UPI ids. No real money moves.

1. **Keys.** In `backend/`, run `python scripts/razorpay_smoke_test.py`. It prints an order id.
2. **Tunnel.** `POST https://<tunnel>/api/razorpay/webhook` without a signature returns 400.
   `GET https://<tunnel>/api/payments/1/status` returns 404.
3. **Booking.** Book an appointment on WhatsApp, pay the link, and wait for the confirmation.
4. **Failed payment.** Choose *Failure* on the test bank page. Nothing is booked. Pay again on the
   same link: the appointment is booked.
5. **Slot gone.** Get a payment link but do not pay. Book the same doctor, date and time for
   another patient in the staff dashboard. Then pay the link. Expect a "refund started" message, a
   "refund processed" message, an escalation in the dashboard, and the refund in Razorpay.
6. **Duplicate event.** Resend a delivered event from the Razorpay dashboard, if it offers this.
   No second message, booking or refund may appear.
7. **Cancellation.** Cancel a paid appointment on WhatsApp. The reply says that the refund was
   started or processed, and the refund appears in Razorpay.

Automated tests, from `backend/`: `python -m pytest tests -q -k "razorpay or payment or tunnel"`.
They never contact Razorpay. `tests/test_razorpay_refund.py` can also run on an empty throwaway
PostgreSQL database: see the top of that file.

## Go-live checklist

- [ ] Razorpay account activated (KYC) and automatic capture switched on
- [ ] Test Mode steps above done on the release version
- [ ] Code change: allow live keys in `_get_client()` in
      `backend/services/payment_gateway_service.py`, which accepts only `rzp_test_` keys today
- [ ] Live keys and a new live webhook secret in the production environment only
- [ ] Live webhook on the production HTTPS domain, not a tunnel, with all events listed above
- [ ] `ENVIRONMENT=production` and `PAYMENT_MODE=razorpay`
- [ ] Migrations 063 to 066 and 068 applied to the production database
- [ ] Background job on (`RAZORPAY_RECONCILE_ENABLED` not `false`)
- [ ] Enough balance in the Razorpay account for refunds
- [ ] A named person checks the escalations list every day
- [ ] One small real payment made and refunded
