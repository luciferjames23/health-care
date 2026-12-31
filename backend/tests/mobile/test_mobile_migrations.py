"""Static checks for the mobile migrations 050-062 and 067 (no database needed).

The SQL itself was verified against a throwaway PostgreSQL 17 instance: tables with
migration-style CHECKs get widened under the same name, tables without CHECKs are left
alone, and a second run changes nothing.
"""
import os
import re

import pytest

MIGRATIONS_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "migrations"
)

FILES = {
    "050": "050_mobile_otp_codes.sql",
    "051": "051_mobile_refresh_tokens.sql",
    "052": "052_mobile_device_tokens.sql",
    "053": "053_mobile_channel_values.sql",
    "054": "054_mobile_idempotency_keys.sql",
    "055": "055_appointments_double_booking_index.sql",
    "056": "056_mobile_chat_flows.sql",
    "057": "057_symptom_department_map.sql",
    "058": "058_appointments_insurance_status.sql",
    "059": "059_mobile_chat_cards.sql",
    "060": "060_mobile_patient_changes.sql",
    "061": "061_mobile_callback_requests.sql",
    "062": "062_mobile_push_notifications.sql",
    "067": "067_mobile_registration_tokens.sql",
}


def read(key):
    with open(os.path.join(MIGRATIONS_DIR, FILES[key]), encoding="utf-8") as fh:
        return fh.read()


def sql_only(text):
    """Strip -- comments so assertions only look at executable SQL."""
    return "\n".join(line.split("--", 1)[0] for line in text.splitlines())


def columns(sql, table):
    body = re.search(r"CREATE TABLE IF NOT EXISTS %s \((.*?)\n\);" % table, sql, re.S).group(1)
    return {line.strip().split()[0]: line.strip().rstrip(",") for line in body.strip().splitlines()}


def test_files_exist_and_sort_after_existing_migrations():
    sql_files = sorted(f for f in os.listdir(MIGRATIONS_DIR) if f.endswith(".sql"))
    mobile_files = list(FILES.values())
    assert [f for f in sql_files if f in mobile_files] == mobile_files
    assert sql_files.index(mobile_files[0]) > sql_files.index("049_create_whatsapp_flow_tokens.sql")


@pytest.mark.parametrize("key", ["050", "051", "052", "054", "055", "056", "057", "059", "060", "061", "062", "067"])
def test_table_migrations_are_idempotent(key):
    sql = sql_only(read(key))
    creates = re.findall(r"CREATE\s+(?:UNIQUE\s+)?(TABLE|INDEX)\s+(IF NOT EXISTS)?", sql, re.I)
    assert creates, "expected CREATE statements"
    assert all(guard for _, guard in creates), "every CREATE must use IF NOT EXISTS"
    assert not re.search(r"\bDROP\s+TABLE\b", sql, re.I)


def test_050_otp_codes_shape():
    sql = sql_only(read("050"))
    cols = columns(sql, "mobile_otp_codes")
    assert list(cols) == ["id", "phone", "code_hash", "expires_at", "attempts", "consumed_at", "created_at"]
    assert cols["id"] == "id BIGSERIAL PRIMARY KEY"
    assert cols["phone"] == "phone VARCHAR(20) NOT NULL"
    assert cols["code_hash"] == "code_hash TEXT NOT NULL"
    assert cols["expires_at"] == "expires_at TIMESTAMPTZ NOT NULL"
    assert cols["attempts"] == "attempts INT DEFAULT 0"
    assert "ON mobile_otp_codes (phone, created_at DESC)" in sql
    assert not re.search(r"\b(code|otp)\s+(VARCHAR|TEXT|INT)", sql, re.I), "plain OTP must not be stored"


def test_051_refresh_tokens_shape():
    cols = columns(sql_only(read("051")), "mobile_refresh_tokens")
    assert list(cols) == [
        "id", "phone", "token_hash", "device_id", "expires_at", "revoked_at", "replaced_by", "created_at",
    ]
    assert cols["token_hash"] == "token_hash TEXT UNIQUE NOT NULL"
    assert cols["device_id"] == "device_id VARCHAR(100)"
    assert cols["replaced_by"] == "replaced_by BIGINT"


def test_052_device_tokens_shape():
    cols = columns(sql_only(read("052")), "mobile_device_tokens")
    assert list(cols) == [
        "id", "phone", "token", "platform", "device_id", "created_at", "last_seen_at", "revoked_at",
    ]
    assert cols["token"] == "token TEXT UNIQUE NOT NULL"
    assert cols["platform"] == "platform VARCHAR(10) CHECK (platform IN ('android', 'ios'))"
    assert cols["last_seen_at"] == "last_seen_at TIMESTAMPTZ DEFAULT NOW()"


def test_060_patient_changes_shape():
    cols = columns(sql_only(read("060")), "mobile_patient_changes")
    assert list(cols) == [
        "id", "patient_id", "changed_by_account", "field_name", "old_value", "new_value", "changed_at",
    ]
    assert cols["patient_id"] == "patient_id BIGINT NOT NULL REFERENCES patients(id)"


def test_067_registration_tokens_shape():
    cols = columns(sql_only(read("067")), "mobile_registration_tokens")
    assert list(cols) == ["id", "phone", "token_hash", "scope", "device_id", "expires_at", "used_at", "patient_id",
                          "created_patient", "created_at"]
    assert cols["token_hash"] == "token_hash TEXT UNIQUE NOT NULL"


def test_053_targets_and_new_values():
    sql = sql_only(read("053"))
    assert "('appointments',  'booking_source', ARRAY['MOBILE_APP']::TEXT[])" in sql
    assert "('conversations', 'channel',        ARRAY['MOBILE_APP', 'WEB']::TEXT[])" in sql
    assert "('notifications', 'channel',        ARRAY['PUSH']::TEXT[])" in sql


def test_053_only_widens_existing_constraints():
    sql = sql_only(read("053"))
    # single DO block, run as one statement by run_migrations.py
    assert sql.strip().startswith("DO $$") and sql.strip().endswith("END $$;")
    # drop uses IF EXISTS and the re-add keeps the existing constraint name
    assert "DROP CONSTRAINT IF EXISTS %I', spec.tbl, con.conname" in sql
    assert "ADD CONSTRAINT %I CHECK (%I IN (%s))'" in sql
    assert "spec.tbl, con.conname, spec.col" in sql
    # keeps every existing value and adds the new ones
    assert "UNION SELECT unnest(spec.new_vals)" in sql
    # skip when already widened (idempotent) and never add where no CHECK exists
    assert "spec.new_vals <@ current_vals" in sql
    assert "has no CHECK constraint, nothing to change" in sql
    assert sql.count("ADD CONSTRAINT") == 1
    # missing tables/columns are skipped, not errors
    assert "to_regclass('public.' || spec.tbl)" in sql


def test_062_push_notifications_shape():
    sql = sql_only(read("062"))
    log = columns(sql, "notification_log")
    assert list(log) == ["id", "booking_id", "kind", "sent_at", "CONSTRAINT"]
    assert log["CONSTRAINT"] == "CONSTRAINT uq_notification_log_booking_kind UNIQUE (booking_id, kind)"
    settings = columns(sql, "mobile_account_settings")
    assert settings["notifications_enabled"] == "notifications_enabled BOOLEAN NOT NULL DEFAULT TRUE"
    assert list(columns(sql, "mobile_push_tickets")) == ["ticket_id", "token", "created_at"]
