-- 053: Allow mobile-app values in existing CHECK constraints.
--   appointments.booking_source  + 'MOBILE_APP'
--   conversations.channel        + 'MOBILE_APP', 'WEB'
--   notifications.channel        + 'PUSH'
--
-- Why this is dynamic instead of a fixed DROP/ADD:
--   * Databases built from migrations 007/009/011 have these CHECKs (default names
--     appointments_booking_source_check, conversations_channel_check,
--     notifications_channel_check), possibly already widened later.
--   * The local DB checked on 2026-12-15 (query A in docs/MOBILE_BUILD_PLAN.md) has NO
--     CHECK constraints on these tables, and the code/dashboard use free-form values such
--     as 'WALK_IN' or 'PORTAL'. Adding a new constraint there could break existing writes.
-- So: every existing single-column CHECK on the column is dropped and re-added under the
-- SAME name with all of its current values PLUS the new ones. Nothing is removed.
-- Where no CHECK exists, nothing is added (the column already accepts the new values).
-- Safe to run repeatedly: a constraint that already allows the new values is left alone.
DO $$
DECLARE
    spec RECORD;
    con RECORD;
    rel REGCLASS;
    col_num SMALLINT;
    current_vals TEXT[];
    all_vals TEXT[];
    found_any BOOLEAN;
BEGIN
    FOR spec IN
        SELECT * FROM (VALUES
            ('appointments',  'booking_source', ARRAY['MOBILE_APP']::TEXT[]),
            ('conversations', 'channel',        ARRAY['MOBILE_APP', 'WEB']::TEXT[]),
            ('notifications', 'channel',        ARRAY['PUSH']::TEXT[])
        ) AS t(tbl, col, new_vals)
    LOOP
        rel := to_regclass('public.' || spec.tbl);
        IF rel IS NULL THEN
            RAISE NOTICE '053: table % not found, skipped', spec.tbl;
            CONTINUE;
        END IF;

        SELECT attnum INTO col_num
        FROM pg_attribute
        WHERE attrelid = rel AND attname = spec.col AND NOT attisdropped;
        IF col_num IS NULL THEN
            RAISE NOTICE '053: column %.% not found, skipped', spec.tbl, spec.col;
            CONTINUE;
        END IF;

        found_any := FALSE;
        FOR con IN
            SELECT conname, pg_get_constraintdef(oid) AS def
            FROM pg_constraint
            WHERE conrelid = rel AND contype = 'c' AND conkey = ARRAY[col_num]
        LOOP
            found_any := TRUE;

            SELECT COALESCE(array_agg(m[1]), ARRAY[]::TEXT[]) INTO current_vals
            FROM regexp_matches(con.def, '''([^'']*)''', 'g') AS m;

            IF spec.new_vals <@ current_vals THEN
                RAISE NOTICE '053: %.% (%) already allows %, unchanged',
                    spec.tbl, spec.col, con.conname, spec.new_vals;
                CONTINUE;
            END IF;

            SELECT array_agg(v ORDER BY v) INTO all_vals
            FROM (SELECT unnest(current_vals) AS v UNION SELECT unnest(spec.new_vals)) u;

            EXECUTE format('ALTER TABLE %I DROP CONSTRAINT IF EXISTS %I', spec.tbl, con.conname);
            EXECUTE format(
                'ALTER TABLE %I ADD CONSTRAINT %I CHECK (%I IN (%s))',
                spec.tbl, con.conname, spec.col,
                (SELECT string_agg(quote_literal(v), ', ') FROM unnest(all_vals) AS v)
            );
            RAISE NOTICE '053: %.% (%) now allows %', spec.tbl, spec.col, con.conname, all_vals;
        END LOOP;

        IF NOT found_any THEN
            RAISE NOTICE '053: %.% has no CHECK constraint, nothing to change', spec.tbl, spec.col;
        END IF;
    END LOOP;
END $$;
