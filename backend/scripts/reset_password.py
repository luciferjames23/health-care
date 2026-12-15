"""
Set a new password for one existing user. The password is typed at a hidden prompt, never
passed as an argument, printed or logged; only its bcrypt hash is stored.

Usage (from backend/, venv active):
    python scripts/reset_password.py <username>
"""
import argparse
import contextlib
import getpass
import io
import os
import sys
import warnings

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

MIN_LENGTH = 10
MAX_BYTES = 72  # bcrypt ignores or rejects anything beyond this


def read_new_password() -> str:
    # Without a real console getpass would echo the password; stop instead.
    warnings.simplefilter("error", getpass.GetPassWarning)
    try:
        password = getpass.getpass("New password: ")
        if not password.strip():
            sys.exit("Refused: password is empty.")
        if len(password) < MIN_LENGTH:
            sys.exit(f"Refused: password must be at least {MIN_LENGTH} characters.")
        if len(password.encode("utf-8")) > MAX_BYTES:
            sys.exit(f"Refused: password must be at most {MAX_BYTES} bytes.")
        if getpass.getpass("Repeat new password: ") != password:
            sys.exit("Refused: the two passwords do not match.")
    except getpass.GetPassWarning:
        sys.exit("Refused: run this in a normal terminal so the password stays hidden.")
    return password


def update_password(username: str, password: str) -> str:
    """Update exactly one user (case-insensitive, like login) and return the stored username."""
    # Silence the startup messages these modules print.
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        import db_config
        from api.auth_helper import get_hashed_password
        conn = db_config.get_db_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE users
                SET password_hash = %s, updated_at = CURRENT_TIMESTAMP
                WHERE LOWER(username) = LOWER(%s)
                RETURNING username;
                """,
                (get_hashed_password(password), username),
            )
            rows = cur.fetchall()
        if len(rows) != 1:
            conn.rollback()
            sys.exit(f"Nothing changed: {len(rows)} users match that username.")
        conn.commit()
        return rows[0][0]
    finally:
        conn.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Set a new password for one user.")
    parser.add_argument("username")
    username = parser.parse_args().username.strip()
    if not username:
        sys.exit("Refused: username is empty.")
    print(f"updated {update_password(username, read_new_password())}")


if __name__ == "__main__":
    main()
