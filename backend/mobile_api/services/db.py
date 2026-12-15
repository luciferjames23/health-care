"""Transaction helper for the mobile API (raw psycopg2 via db_config.get_db_connection)."""
from contextlib import contextmanager

import db_config
from mobile_api.errors import MobileError


@contextmanager
def transaction():
    """Yield a cursor inside one transaction.

    Commits on success AND when a MobileError is raised: a MobileError is a deliberate
    business outcome whose writes must persist (e.g. a failed OTP attempt counter, or
    revoking all tokens after refresh-token reuse). Any other exception rolls back.
    autocommit is forced off for the duration (advisory locks / FOR UPDATE need a real
    transaction) and restored before the connection goes back to the pool.
    """
    conn = db_config.get_db_connection()
    previous_autocommit = conn.autocommit
    try:
        if previous_autocommit:
            conn.autocommit = False
        cur = conn.cursor()
        try:
            yield cur
        except MobileError:
            conn.commit()
            raise
        except BaseException:
            conn.rollback()
            raise
        else:
            conn.commit()
        finally:
            cur.close()
    finally:
        try:
            if previous_autocommit:
                conn.autocommit = True
        finally:
            conn.close()
