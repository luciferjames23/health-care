-- 055: One active appointment per doctor, date and time, enforced by the database.
-- Migration 007 defines this index for all dates, but it cannot be created where imported history
-- already contains double-booked slots. This version covers appointments from 2026-12-15 onwards and
-- leaves older rows unchanged. Where the index from 007 already exists, nothing happens.
CREATE UNIQUE INDEX IF NOT EXISTS idx_appointments_double_booking
ON appointments (doctor_id, appointment_date, appointment_time)
WHERE status NOT IN ('CANCELLED', 'RESCHEDULED')
  AND appointment_date >= DATE '2026-12-15';
