DO $$ BEGIN
    IF (SELECT array_agg(version_num) FROM public.alembic_version)
            IS DISTINCT FROM ARRAY['20261218_0001_result_per_run']::varchar[] THEN
        RAISE EXCEPTION 'queue-indexes requires 20261218_0001_result_per_run';
    END IF;
END $$;
