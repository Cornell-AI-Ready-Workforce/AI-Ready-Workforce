-- Aggregate across registered tenants without disabling forced row-level security.
BEGIN;
SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';
SET LOCAL row_security = on;
SET LOCAL TIME ZONE 'UTC';

DO $$
DECLARE
    tenant text;
    item record;
    storage_query text;
    months date[] := '{}';
    session_counts bigint[] := '{}';
    stored_bytes numeric[] := '{}';
    starts timestamptz[] := '{}';
    ends timestamptz[] := '{}';
    waits double precision[] := '{}';
    models text[] := '{}';
    codes text[] := '{}';
    failures bigint[] := '{}';
    largest bigint := 0;
BEGIN
    RAISE NOTICE 'capacity-census: read_only=% statement_timeout=%',
        current_setting('transaction_read_only'), current_setting('statement_timeout');
    RAISE NOTICE 'capacity-census: database_bytes=% default_toast_compression=%',
        pg_database_size(current_database()), current_setting('default_toast_compression');
    FOR item IN
        SELECT relname, pg_total_relation_size(oid) AS total_bytes,
               CASE WHEN reltoastrelid = 0 THEN 0 ELSE pg_total_relation_size(reltoastrelid) END AS toast_bytes
        FROM pg_catalog.pg_class
        WHERE relnamespace = 'public'::regnamespace AND relkind = 'r'
        ORDER BY total_bytes DESC, relname LIMIT 10
    LOOP
        RAISE NOTICE 'capacity-census: table=% total_bytes=% toast_bytes=%',
            item.relname, item.total_bytes, item.toast_bytes;
    END LOOP;

    -- Size each stored value directly. A whole tuple can contain just a TOAST pointer.
    -- Only catalog identifiers enter the SQL text. The tenant is a bound parameter.
    WITH sources AS (
        SELECT c.relname,
               string_agg(format('coalesce(pg_column_size(t.%I), 0)::bigint', a.attname), ' + ') AS bytes
        FROM pg_catalog.pg_class c JOIN pg_catalog.pg_attribute a ON a.attrelid = c.oid
        WHERE c.relnamespace = 'public'::regnamespace AND c.relkind = 'r'
          AND a.attnum > 0 AND NOT a.attisdropped
        GROUP BY c.relname
        HAVING bool_or(a.attname = 'tenant_id')
           AND (c.relname = 'sessions' OR bool_or(a.attname = 'session_id'))
    )
    SELECT string_agg(
        CASE WHEN relname = 'sessions' THEN format(
            'SELECT date_trunc(''month'', t.created_at)::date AS month, count(*) AS n, sum(%s) AS bytes
             FROM public.sessions t WHERE t.tenant_id = $1 GROUP BY 1', bytes)
        ELSE format(
            'SELECT date_trunc(''month'', s.created_at)::date, 0, sum(%s)
             FROM public.%I t JOIN public.sessions s ON s.tenant_id = t.tenant_id AND s.id = t.session_id
             WHERE t.tenant_id = $1 GROUP BY 1', bytes, relname)
        END, ' UNION ALL ' ORDER BY (relname = 'sessions') DESC)
    INTO storage_query FROM sources;

    FOR tenant IN
        SELECT id FROM public.organizations
        UNION SELECT tenant_id FROM public.tenant_public_profiles
        UNION SELECT tenant_id FROM public.job_dispatch_summary
        UNION SELECT NULLIF(current_setting('aiw.migration_tenant_id', true), '')
            WHERE NULLIF(current_setting('aiw.migration_tenant_id', true), '') IS NOT NULL
    LOOP
        PERFORM set_config('app.current_tenant_id', tenant, true);
        largest := greatest(largest, (SELECT count(*) FROM public.employee_links WHERE tenant_id = tenant));

        FOR item IN EXECUTE storage_query USING tenant LOOP
            months := array_append(months, item.month);
            session_counts := array_append(session_counts, item.n);
            stored_bytes := array_append(stored_bytes, item.bytes);
        END LOOP;

        WITH submissions AS (
            SELECT session_id, min(created_at) AS submitted_at
            FROM public.event_logs WHERE tenant_id = tenant AND event_type = 'session_submitted'
            GROUP BY session_id
        ), intervals AS (
            SELECT s.created_at AS opened,
                   coalesce(p.submitted_at, e.submitted_at,
                       CASE WHEN s.status IN ('active', 'ready', 'in_progress') THEN now()
                            ELSE s.updated_at END) AS closed
            FROM public.sessions s
            LEFT JOIN submissions e ON e.session_id = s.id
            LEFT JOIN public.assessment_participants p ON p.session_id = s.id AND p.tenant_id = s.tenant_id
            WHERE s.tenant_id = tenant
        )
        SELECT starts || coalesce(array_agg(opened), '{}'), ends || coalesce(array_agg(closed), '{}')
        INTO starts, ends FROM intervals WHERE opened < closed;

        SELECT waits || coalesce(array_agg((extract(epoch FROM (first_claim - created_at)) * 1000)::double precision), '{}')
        INTO waits FROM (
            SELECT j.created_at, min(a.started_at) AS first_claim
            FROM public.job_runs j JOIN public.job_attempts a ON a.tenant_id = j.tenant_id AND a.job_id = j.id
            WHERE j.tenant_id = tenant AND j.job_type = 'score' AND a.attempt_no = 1
            GROUP BY j.id, j.created_at
        ) claims;

        FOR item IN
            WITH calls AS (
                SELECT CASE WHEN model_id_called COLLATE "C" ~ '^[A-Za-z0-9][A-Za-z0-9_./:-]{0,127}$'
                            THEN model_id_called ELSE '[unrecognized]' END AS model,
                       CASE WHEN pg_input_is_valid(request_params::text, 'jsonb')
                            THEN request_params::text::jsonb ->> 'http_status' END AS status,
                       finish_reason
                FROM public.llm_call_records WHERE tenant_id = tenant
            ), failed AS (
                SELECT model, CASE WHEN status ~ '^[45][0-9]{2}$' THEN status
                                   WHEN finish_reason IN ('error', 'failed') THEN finish_reason END AS code
                FROM calls
            )
            SELECT model, code, count(*) AS n FROM failed WHERE code IS NOT NULL GROUP BY model, code
        LOOP
            models := array_append(models, item.model);
            codes := array_append(codes, item.code);
            failures := array_append(failures, item.n);
        END LOOP;
    END LOOP;

    FOR item IN
        SELECT to_char(m, 'YYYY-MM') AS month, sum(n) AS sessions, round(sum(b) / sum(n)) AS mean_bytes
        FROM unnest(months, session_counts, stored_bytes) AS rows(m, n, b) GROUP BY m ORDER BY m
    LOOP
        RAISE NOTICE 'capacity-census: month=% sessions=% stored_bytes_per_session=%',
            item.month, item.sessions, item.mean_bytes;
    END LOOP;

    -- Midnight markers carry open sessions into days without any starts or ends.
    FOR item IN
        WITH changes AS (
            SELECT unnest(starts) AS at_time, 1 AS delta
            UNION ALL SELECT unnest(ends), -1
            UNION ALL SELECT generate_series(date_trunc('day', (SELECT min(d) FROM unnest(starts) d)),
                                             date_trunc('day', (SELECT max(d) FROM unnest(ends) d)), '1 day'), 0
        ), counts AS (
            SELECT at_time::date AS day, sum(delta) OVER (ORDER BY at_time) AS concurrent FROM changes
        )
        SELECT day, max(concurrent) AS peak FROM counts GROUP BY day ORDER BY day
    LOOP
        RAISE NOTICE 'capacity-census: day=% peak_open_sessions=%', item.day, item.peak;
    END LOOP;
    RAISE NOTICE 'capacity-census: score_queue_wait_p95_ms=%',
        (SELECT percentile_cont(0.95) WITHIN GROUP (ORDER BY ms) FROM unnest(waits) AS ms);
    FOR item IN
        SELECT model, code, sum(n) AS total FROM unnest(models, codes, failures) AS rows(model, code, n)
        GROUP BY model, code ORDER BY model, code
    LOOP
        RAISE NOTICE 'capacity-census: model=% error_code=% failed_calls=%', item.model, item.code, item.total;
    END LOOP;
    RAISE NOTICE 'capacity-census: largest_organization_people=%', largest;
EXCEPTION
    WHEN query_canceled OR OTHERS THEN
        RAISE EXCEPTION USING ERRCODE = SQLSTATE, MESSAGE = 'capacity-census: failed SQLSTATE ' || SQLSTATE;
END $$;
ROLLBACK;
