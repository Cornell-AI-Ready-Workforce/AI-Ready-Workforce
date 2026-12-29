-- Lists the rows that assignment-names.sql would change. See assignment-names.md.
BEGIN;
SET TRANSACTION READ ONLY;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';

DO $$
DECLARE
    tenant text;
    item record;
    names integer := 0;
    titles integer := 0;
    rows text := '';
BEGIN
    -- Forced row level security shows one tenant at a time.
    FOR tenant IN SELECT id FROM public.organizations ORDER BY id LOOP
        PERFORM set_config('app.current_tenant_id', tenant, true);
        -- The assigned copy keeps the library title of its version, so no library row is read.
        FOR item IN
            SELECT a.id, a.run_id, a.scenario_name AS saved, c.title AS current, r.title = a.scenario_name AS title_follows
            FROM public.scenario_assignments AS a
            JOIN public.task_families AS f ON f.tenant_id = a.tenant_id AND f.id = a.task_family_id
            JOIN public.case_specs AS c ON c.tenant_id = f.tenant_id AND c.id = f.case_id
            JOIN public.assessment_runs AS r ON r.tenant_id = a.tenant_id AND r.id = a.run_id
            WHERE a.tenant_id = tenant AND a.mode = 'follow_latest' AND a.removed_at IS NULL
                AND a.scenario_name <> c.title
            ORDER BY a.id
        LOOP
            RAISE NOTICE 'assignment-names-read: tenant % assignment % run % name "%" -> "%"; run title %',
                tenant, item.id, item.run_id, item.saved, item.current,
                CASE WHEN item.title_follows THEN 'changes' ELSE 'stays' END;
            -- %L quotes each name, so two different lists never give the same text.
            rows := rows || format('%s|%s|%s|%L|%L|%s;', tenant, item.id, item.run_id, item.saved, item.current,
                item.title_follows);
            names := names + 1;
            titles := titles + item.title_follows::integer;
        END LOOP;
    END LOOP;
    RAISE NOTICE 'assignment-names-read: % names, % run titles, digest %', names, titles, md5(rows);
END $$;
ROLLBACK;
