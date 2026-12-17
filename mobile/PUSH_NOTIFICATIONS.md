# Push notifications

The app gets appointment notifications through the Expo push service: booking confirmed, rescheduled,
cancelled, and reminders 24 hours and 2 hours before a CONFIRMED appointment (hospital time, `HOSPITAL_TIMEZONE`,
default Asia/Kolkata, the same zone as Asia/Calcutta).

The text shows only the time and the doctor's surname, for example
`Appointment reminder: tomorrow at 10:30 with Dr. Rao`. The data carries only `type` and `booking_id`.

## 1. Database (once)

From the `backend` folder, apply the one migration on its own (not with `run_migrations.py`). Running it again is safe.

```powershell
psql -h <host> -p <port> -U <user> -d <database> -v ON_ERROR_STOP=1 -1 -f migrations/062_mobile_push_notifications.sql
```

It adds `notification_log` (one row per reminder sent, unique on booking id and kind), `mobile_account_settings`
(`notifications_enabled`, default true) and `mobile_push_tickets` (receipts still to read).

## 2. Firebase file for Android builds (once)

Android push needs `google-services.json` from the Firebase project of the package `com.hospital.patientdesk`.
Never commit it: it is in `.gitignore` and `.easignore`. Store it as an EAS file variable, from the `mobile` folder:

```powershell
eas env:create --scope project --name GOOGLE_SERVICES_JSON --type file --value ./google-services.json --visibility secret --environment development --environment preview --environment production
```

`app.config.js` passes it to `android.googleServicesFile`. Then delete the local copy, or keep it outside the repository.

Expo also needs the Firebase service account key (FCM V1) to send to Android: `eas credentials` > Android >
production > Google Service Account > "Manage your Google Service Account Key for Push Notifications (FCM V1)".

## 3. Backend settings (optional)

| Variable | Default | |
|---|---|---|
| `MOBILE_PUSH_ENABLED` | `true` | `false` stops all sending |
| `PUSH_REMINDER_INTERVAL` | `300` | seconds between reminder runs |
| `EXPO_ACCESS_TOKEN` | empty | only when "Enhanced security for push notifications" is on in Expo |

## Expo Go

Expo Go cannot receive push on Android. The app does not load expo-notifications there: no question, no token,
and Profile says notifications work only in the installed app. Test with an APK (`eas build --profile preview`).

## Manual test

1. Apply the migration, restart the backend. The log shows `[PUSH_SCHEDULER] Registered ...`.
2. Install a preview APK on an Android phone and sign in. "Get reminders about your appointments" appears.
   Tap "Turn on", then allow. `mobile_device_tokens` has a row for the account with `revoked_at` empty.
3. Book an appointment in the app. "Appointment confirmed: ... with Dr. <surname>" arrives.
   Reschedule it, then cancel it: one notification each. The lock screen shows no name and no reason.
4. Book a CONFIRMED appointment about 24 hours ahead (or set `created_at` back and the time 1 hour ahead).
   Within 5 minutes one reminder arrives. Restart the backend: it does not come again. `notification_log` has the row.
5. Close the app completely, tap a notification: the app starts and opens that booking. Same with the app in the
   background. A notification without a booking opens My Appointments.
6. Profile > "Appointment notifications" off: the token row is revoked and nothing more arrives. On again: it is back.
7. Sign out: the token row is revoked. Sign in again: it is active again.
8. Uninstall the app and trigger a notification: within about 15 minutes after the next run, the token row is deleted.
9. Sign in with a new install and tap "Not now": the question never appears again; only the Profile switch turns it on.
